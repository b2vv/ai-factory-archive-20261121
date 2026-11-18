"""Static checks for the semantic-consistency guidance in the design skills (text only)."""
import hashlib,re,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
SKILLS=ROOT/'skills'
REF=SKILLS/'ux-review/references/semantic-consistency.md'
RULES=SKILLS/'ux-review/references/rules.md'
CONCEPT=SKILLS/'anti-slop-design/references/concept-fit.md'
# design-pass §3 priority paragraph must stay byte-identical (facade contract unchanged).
PRIORITY_SHA='90aea3d5a32f00b69199653c8fbbc8946aedc5bd36a95c1c91d82daf18468d8b'
NEW_RULES=['Same role, same treatment','Distinguishable roles','Variants follow context','Values through the system','Sizes map to roles','Importance follows weight','Affordance consistency']
def headings(path):return {m.group(1) for m in re.finditer(r'^#{2,3} (\d+)\.',path.read_text(),re.M)}
class DesignSemanticsText(unittest.TestCase):
 def test_file_qualified_section_mentions_resolve(self):
  targets={'semantic-consistency':REF,'concept-fit':CONCEPT}
  for md in SKILLS.rglob('*.md'):
   text=md.read_text()
   for name,target in targets.items():
    for m in re.finditer(name+r' §(\d+)',text):
     self.assertTrue(target.is_file(),f'{md}: {name} referenced but absent')
     self.assertIn(m.group(1),headings(target),f'{md}: {name} §{m.group(1)} has no heading')
 def test_new_rules_use_native_form_once(self):
  text=RULES.read_text()+'\n'+REF.read_text()
  for name in NEW_RULES:
   blocks=[b for b in re.split(r'\n(?=\[)',text) if b.startswith('[consistency] '+name)]
   self.assertEqual(len(blocks),1,name)
   self.assertIn('→ violation:',blocks[0]);self.assertEqual(len(re.findall(r'https://\S+',blocks[0])),1,name)
  wcag=[b for b in re.split(r'\n(?=\[)',text) if b.startswith('[wcag] 1.4.1 ')]
  self.assertEqual(len(wcag),1);self.assertIn('→ violation:',wcag[0])
  names=re.findall(r'^\[consistency\] ([^—\n]+?) —',RULES.read_text(),re.M)
  self.assertEqual(len(names),len(set(names)))
 def test_facade_priority_and_measurement_boundaries_unchanged(self):
  dp=(SKILLS/'design-pass/SKILL.md').read_text()
  line=next(l for l in dp.splitlines() if l.startswith('The explicit user request defines the goal.'))
  self.assertEqual(hashlib.sha256(line.encode()).hexdigest(),PRIORITY_SHA)
  for md in SKILLS.rglob('*.md'):
   for sentence in re.split(r'(?<=[.;])\s',md.read_text()):
    if '`style`' in sentence and 'PASS' in sentence:
     self.assertRegex(sentence,r'never|not|excluded|no ',f'{md}: style/PASS sentence must be a boundary: {sentence[:120]}')
 def test_concept_fit_keeps_two_separate_outcome_sets(self):
  if not CONCEPT.is_file():self.skipTest('concept-fit reference not yet present')
  text=CONCEPT.read_text()
  for word in ['`compatible`','`extends concept`','`conflicts`','`fits`','`NOT_TESTED`']:self.assertIn(word,text)
  self.assertIn('never reported as `fits`',text)
  self.assertIn('`compatible` never stands in for a visual fit',text)
if __name__=='__main__':unittest.main(verbosity=2)
