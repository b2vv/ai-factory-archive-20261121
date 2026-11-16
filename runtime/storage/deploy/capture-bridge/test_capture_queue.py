"""Synthetic-only durability, private spool and transport fault tests; no live archive."""
import io
import json
import multiprocessing
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs
sys.path.insert(0, str(Path(__file__).resolve().parent))
import capture_bridge as bridge
from capture_queue import Queue, canonical_body, REDACTED, deadline, DeadlineExpired, contains_credential

SCOPE = {'endpoint':'http://127.0.0.1:8780','project':'fixture','source':'fixture','principal':'agent:fixture'}

def records(suffix='1', text='fixture answer'):
    return [{'type':'user','uuid':'U'+suffix,'parentUuid':'','sessionId':'S',
             'message':{'role':'user','content':[{'type':'text','text':'fixture prompt'}]}},
            {'type':'assistant','uuid':'A'+suffix,'parentUuid':'U'+suffix,'sessionId':'S',
             'message':{'role':'assistant','content':[{'type':'text','text':text}]}}]


def parallel(root, number, output):
    try:
        q = Queue(root,SCOPE)
        key,body = canonical_body(records(str(number)))
        q.enqueue(key,body,2)
        item = q.claim()
        output.put(item['id'] if item else None)
        q.close()
    except Exception as e:
        output.put(type(e).__name__)


class Spool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()/'queue'
        self.q = Queue(self.root,SCOPE)
        self.addCleanup(self.q.close)
        self.key,self.body = canonical_body(records())

    def test_restart_durable_exact_payload_and_receipt(self):
        self.q.enqueue(self.key,self.body,2)
        other = Queue(self.root,SCOPE)
        self.addCleanup(other.close)
        item = other.claim()
        self.assertEqual(item['body'],self.body)
        other.finish(item,{'delivered':True})
        self.assertEqual(self.q.enqueue(self.key,self.body,2),'done')
        self.assertIsNone(self.q.claim())
        self.assertEqual(self.q.db.execute('SELECT body FROM items').fetchone()[0],None)

    def test_crash_after_claim_consumes_attempt_and_lease(self):
        self.q.enqueue(self.key,self.body,2)
        first=self.q.claim(now=100)
        self.assertIsNone(self.q.claim(now=159))
        second=self.q.claim(now=161)
        self.assertEqual(second['body'],first['body'])
        self.assertEqual(second['attempts'],2)
        self.q.finish(first,{'delivered':True},now=162)
        self.assertEqual(self.q.status()['pending'],1) # stale worker cannot ACK new claim
        self.q.finish(second,{'delivered':True},now=163)
        self.assertEqual(self.q.status()['receipts'],1)

    def test_actual_process_death_during_transaction_rolls_back(self):
        self.q.enqueue(self.key,self.body,2)
        code="import sqlite3,os; c=sqlite3.connect(%r); c.execute('BEGIN IMMEDIATE'); c.execute('DELETE FROM items'); os._exit(9)" % str(self.q.path)
        proc=subprocess.run([sys.executable,'-c',code])
        self.assertEqual(proc.returncode,9)
        self.assertEqual(self.q.status()['pending'],1)

    def test_attempt_ceiling_survives_repeated_crashes(self):
        self.q.max_attempts=2
        self.q.enqueue(self.key,self.body,2)
        self.q.claim(now=0); self.q.claim(now=61)
        self.assertIsNone(self.q.claim(now=122))
        self.assertEqual(self.q.status()['blocked'],1)

    def test_parallel_enqueue_claim_no_double_claim(self):
        ctx=multiprocessing.get_context('fork'); output=ctx.Queue()
        children=[ctx.Process(target=parallel,args=(str(self.root),i,output)) for i in range(8)]
        for p in children:p.start()
        for p in children:p.join(5);self.assertEqual(p.exitcode,0)
        claims=[output.get(timeout=2) for _ in children]
        self.assertEqual(len(set(claims)),8)
        self.assertTrue(all(isinstance(c,str) and len(c)==64 for c in claims))
        self.assertEqual(self.q.status()['pending'],8)

    def test_parallel_same_turn_deduplicates(self):
        ctx=multiprocessing.get_context('fork'); output=ctx.Queue()
        children=[ctx.Process(target=parallel,args=(str(self.root),1,output)) for _ in range(6)]
        for p in children:p.start()
        for p in children:p.join(5);self.assertEqual(p.exitcode,0)
        claims=[output.get(timeout=2) for _ in children]
        self.assertEqual(sum(c is not None for c in claims),1)
        self.assertEqual(self.q.status()['pending'],1)

    def test_full_no_eviction_or_overwrite(self):
        self.q.max_items=1
        self.q.enqueue(self.key,self.body,2)
        key,body=canonical_body(records('2'))
        with self.assertRaisesRegex(ValueError,'queue full'):self.q.enqueue(key,body,2)
        self.assertEqual(self.q.status()['pending'],1)
        with self.assertRaisesRegex(ValueError,'conflict'):self.q.enqueue(self.key,b'changed',2)
        self.assertEqual(self.q.claim()['body'],self.body)

    def test_payload_and_receipt_limits(self):
        self.q.max_bytes=1
        with self.assertRaisesRegex(ValueError,'queue full'):self.q.enqueue(self.key,self.body,2)
        self.q.max_bytes=100000
        self.q.enqueue(self.key,self.body,2)
        self.q.finish(self.q.claim(),{'delivered':True})
        self.q.max_receipts=1
        key,body=canonical_body(records('2'))
        with self.assertRaisesRegex(ValueError,'queue full'):self.q.enqueue(key,body,2)
        self.assertEqual(self.q.enqueue(self.key,self.body,2),'done')

    def test_route_and_principal_isolation(self):
        self.q.enqueue(self.key,self.body,2)
        for field in SCOPE:
            other=Queue(self.root,{**SCOPE,field:'other'})
            self.assertIsNone(other.claim());other.close()
        self.assertEqual(self.q.status()['pending'],1)

    def test_4xx_blocked_and_explicit_remediation(self):
        for code in (400,401,403,404,409,413,422):
            key,body=canonical_body(records(str(code)))
            self.q.enqueue(key,body,2)
            item=self.q.claim()
            self.assertEqual(self.q.finish(item,{'http_status':code}),'blocked')
            self.assertIsNone(self.q.claim())
        self.assertEqual(self.q.status()['blocked'],7)
        self.assertEqual(self.q.retry_blocked(),7)
        self.assertEqual(self.q.status()['pending'],7)

    def test_408_429_5xx_and_transport_backoff(self):
        for i,result in enumerate(({'http_status':408},{'http_status':429},{'http_status':503},{'error':'timeout'})):
            key,body=canonical_body(records(str(i)))
            self.q.enqueue(key,body,2)
            item=self.q.claim(now=0)
            self.assertEqual(self.q.finish(item,result,now=0),'pending')
        self.assertIsNone(self.q.claim(now=4))
        self.assertIsNotNone(self.q.claim(now=5))

    def test_private_modes_and_symlink_refusal(self):
        self.assertEqual(self.root.stat().st_mode & 0o777,0o700)
        self.assertEqual(self.q.path.stat().st_mode & 0o777,0o600)
        alias=self.root.parent/'alias';alias.symlink_to(self.root)
        with self.assertRaises(ValueError):Queue(alias,SCOPE)
        os.chmod(self.root,0o755)
        with self.assertRaises(ValueError):Queue(self.root,SCOPE)
        os.chmod(self.root,0o700)
        os.chmod(self.q.path,0o644)
        with self.assertRaises(ValueError):Queue(self.root,SCOPE)

    def test_hardlink_refusal(self):
        os.link(self.q.path,self.root/'linked')
        with self.assertRaises(ValueError):Queue(self.root,SCOPE)

    def test_payload_corruption_blocked(self):
        self.q.enqueue(self.key,self.body,2)
        self.q.db.execute("UPDATE items SET body=X'00'")
        self.assertIsNone(self.q.claim())
        self.assertEqual(self.q.status()['blocked'],1)

    def test_busy_database_bounded(self):
        lock=sqlite3.connect(self.q.path)
        lock.execute('BEGIN IMMEDIATE')
        start=time.monotonic()
        try:
            with self.assertRaises(sqlite3.OperationalError):self.q.enqueue(self.key,self.body,2)
        finally:lock.rollback();lock.close()
        self.assertLess(time.monotonic()-start,.5)

    def test_joined_redaction_and_private_payload(self):
        recs=records(text='safe')
        recs[1]['message']['content']=[{'type':'text','text':'password'},{'type':'text','text':': should-not-persist'}]
        key,body=canonical_body(recs)
        self.assertNotIn(b'should-not-persist',body)
        self.assertIn(REDACTED.encode(),body)
        self.q.enqueue(key,body,2)
        self.assertNotIn(b'should-not-persist',self.q.path.read_bytes())
        self.assertNotIn('body',self.q.status())

    def test_transport_connection_refused_retains_exact_body(self):
        self.q.enqueue(self.key,self.body,2)
        item=self.q.claim(now=0)
        def refused(*args,**kwargs):raise ConnectionRefusedError()
        result=bridge.post_body('http://127.0.0.1:8780','fixture','fixture',{},item['body'],2,opener=refused)
        self.assertFalse(result.get('delivered',False))
        self.q.finish(item,result,now=0)
        self.assertEqual(self.q.claim(now=5)['body'],self.body)

    def test_completed_payload_removed_from_database(self):
        key,body=canonical_body(records(text='distinct-private-message-canary'))
        self.q.enqueue(key,body,2)
        self.q.finish(self.q.claim(),{'delivered':True})
        self.assertNotIn(b'distinct-private-message-canary',self.q.path.read_bytes())

    def test_go_sanitizer_boundary_and_fold_regressions(self):
        for text in ('toKen: value','paſſword: value','token\n: value','token\f: value'):
            self.assertTrue(contains_credential(text),repr(text))
        for text in ('token\v: value','apİ_key: value','apı_key: value','ſecret: value'):
            self.assertFalse(contains_credential(text),repr(text))

    def test_nested_wall_deadline(self):
        start=time.monotonic()
        with self.assertRaises(DeadlineExpired):
            with deadline(.1):
                with deadline(1):time.sleep(1)
        self.assertLess(time.monotonic()-start,.5)


class Loopback(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.requests=[];self.stored={};self.delay=0;self.response=200;self.bad=False;self.wrong_receipts=False;self.redirect=None
        fixture=self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body=self.rfile.read(int(self.headers['Content-Length']))
                fixture.requests.append(body)
                recs=list(map(json.loads,body.splitlines()))
                for r in recs:fixture.stored[(r['sessionId'],r['uuid'])]=r
                query=parse_qs(urlsplit(self.path).query)
                receipts=[json.dumps([query['project'][0],query['source_instance'][0],r['sessionId'],r['uuid']]) for r in recs]
                if fixture.wrong_receipts:receipts=['["wrong-project"]']
                time.sleep(fixture.delay)
                self.send_response(fixture.response)
                if fixture.redirect:self.send_header('Location',fixture.redirect)
                self.end_headers()
                try:self.wfile.write(json.dumps({'accepted':0 if fixture.bad else len(recs),'committed':len(recs),'receipts':receipts}).encode())
                except (BrokenPipeError,ConnectionResetError):pass
            def log_message(self,*args):pass
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.credential=self.root/'credential.json'
        self.credential.write_text(json.dumps({'principal_id':'fixture','epoch':1,'secret':'SYNTHETIC-CREDENTIAL'}));self.credential.chmod(0o600)
        self.transcript=self.root/'transcript'
        self.transcript.write_text('\n'.join(json.dumps(r) for r in records()))
        self.env={k:v for k,v in os.environ.items() if not k.startswith('AF_CAPTURE_')}
        self.env.update(AF_CAPTURE_ENDPOINT=f'http://127.0.0.1:{self.server.server_port}',AF_CAPTURE_PROJECT='fixture',AF_CAPTURE_SOURCE='fixture',AF_CAPTURE_AGENT_CREDENTIAL_FILE=str(self.credential),AF_CAPTURE_READ_ATTEMPTS='1')
        self.scope={**SCOPE,'endpoint':self.env['AF_CAPTURE_ENDPOINT']}

    def invoke(self,mode=None):
        args=[sys.executable,'-I','-B',str(Path(bridge.__file__))]+(['--'+mode] if mode else [])
        start=time.monotonic()
        proc=subprocess.run(args,env=self.env,input=json.dumps({'hook_event_name':'Stop','session_id':'S','transcript_path':str(self.transcript)}),text=True,capture_output=True,timeout=10)
        self.assertEqual(proc.returncode,0)
        self.assertLess(time.monotonic()-start,9)
        self.assertNotIn('SYNTHETIC-CREDENTIAL',proc.stderr)
        self.assertNotIn('fixture answer',proc.stderr)
        return json.loads(proc.stderr.split('af-claude-capture ')[-1])

    def due_now(self):
        q=Queue(self.root/'capture-queue',self.scope)
        q.db.execute('UPDATE items SET next=0');q.close()

    def test_timeout_after_commit_replay_exact_after_restart(self):
        self.delay=1.4
        first=self.invoke()
        self.assertFalse(first['delivered']);self.assertTrue(first['queued'])
        self.assertEqual(len(self.stored),2)
        self.delay=0;self.due_now()
        second=self.invoke('flush')
        self.assertTrue(second['delivered'])
        self.assertEqual(self.requests[0],self.requests[1])
        self.assertEqual(len(self.stored),2)
        self.assertTrue(self.invoke()['deduplicated'])
        self.assertEqual(len(self.requests),2)

    def test_offline_queue_then_flush_without_new_hook(self):
        self.response=503
        first=self.invoke();self.assertFalse(first['delivered'])
        self.response=200;self.due_now()
        self.assertTrue(self.invoke('flush')['delivered'])
        self.assertEqual(self.requests[0],self.requests[1])

    def test_invalid_ack_retained(self):
        self.bad=True
        self.assertFalse(self.invoke()['delivered'])
        self.assertEqual(self.invoke('status')['queue']['pending'],1)

    def test_wrong_identity_ack_retained(self):
        self.wrong_receipts=True
        self.assertFalse(self.invoke()['delivered'])
        self.assertEqual(self.invoke('status')['queue']['pending'],1)

    def test_redirect_never_followed(self):
        self.response=302;self.redirect=f'http://127.0.0.1:{self.server.server_port}/credential-leak'
        self.assertFalse(self.invoke()['delivered'])
        self.assertEqual(len(self.requests),1)

    def test_status_fifo_never_blocks_hook(self):
        fifo=self.root/'status-fifo';os.mkfifo(fifo)
        self.env['AF_CAPTURE_STATUS_FILE']=str(fifo)
        start=time.monotonic()
        self.assertTrue(self.invoke()['delivered'])
        self.assertLess(time.monotonic()-start,2)

    def test_status_symlink_is_not_followed(self):
        target=self.root/'log';target.write_text('unchanged')
        link=self.root/'log-link';link.symlink_to(target)
        self.env['AF_CAPTURE_STATUS_FILE']=str(link)
        self.assertTrue(self.invoke()['delivered'])
        self.assertEqual(target.read_text(),'unchanged')

    def test_denial_not_retried_on_next_hook(self):
        self.response=403
        self.assertEqual(self.invoke()['current_state'],'blocked')
        self.invoke()
        self.assertEqual(len(self.requests),1)
        self.assertEqual(self.invoke('status')['queue']['blocked'],1)

    def test_worker_recovers_without_further_hook(self):
        self.response=503;self.invoke()
        self.response=200;self.due_now()
        proc=subprocess.Popen([sys.executable,'-I','-B',str(Path(bridge.__file__)),'--worker'],env=self.env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        try:
            end=time.monotonic()+5
            while time.monotonic()<end:
                if len(self.requests)>=2:break
                time.sleep(.05)
            self.assertEqual(len(self.requests),2)
        finally:proc.terminate();proc.communicate(timeout=3)
        self.assertEqual(self.invoke('status')['queue']['receipts'],1)

if __name__=='__main__':unittest.main()
