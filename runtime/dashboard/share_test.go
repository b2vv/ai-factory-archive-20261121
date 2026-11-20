package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

func TestSharedDashboardBoundary(t *testing.T) {
	const host = "factory-example.runkiri.cloud"
	password := strings.Repeat("a", 64) // fixture only
	calls := 0
	ownerPassword := strings.Repeat("c", 64)
	accounts := map[string]shareAccount{
		"owner":      {digest: sha256.Sum256([]byte(ownerPassword)), access: shareFull},
		"colleagues": {digest: sha256.Sum256([]byte(password)), access: shareStatus},
	}
	read := func() snapshot {
		calls++
		return snapshot{CheckedAt: time.Unix(0, 0).UTC(), Projects: []project{
			{ID: "factory", Name: "PRIVATE_NAME", State: "Recorded", Revision: "PRIVATE_REVISION",
				Task: "PRIVATE_TASK", Next: "PRIVATE_NEXT", DetailID: "PRIVATE_DETAIL", DetailToken: "PRIVATE_TOKEN",
				Observed: "PRIVATE_TIME", Provenance: "PRIVATE_PROVENANCE", Workflow: "PRIVATE_WORKFLOW",
				Stages: []stage{{Name: "PRIVATE_STAGE", State: "PRIVATE_STAGE_STATE", Source: "PRIVATE_SOURCE"}}},
			{ID: "courses", State: "PRIVATE_STATE"},
			{ID: "unexpected", State: "Recorded", Name: "PRIVATE_PROJECT"},
		}}
	}
	owner := dashboardAtOrigin(host, "https://"+host, func(_ context.Context) snapshot { return read() }, func(id string) (project, feedRecord) {
		return project{DetailToken: "PRIVATE_TOKEN"}, feedRecord{Markdown: "PRIVATE_MARKDOWN"}
	})
	handler := sharedDashboard(host, accounts, owner, read)

	for _, tc := range []struct {
		method, path, authority, auth, origin, fetchSite string
		duplicate                                        string
		want                                             int
	}{
		{"GET", "/", host, "", "", "", "", 401},
		{"GET", "/api/status", host, "", "", "", "", 401},
		{"GET", "/style.css", host, "", "", "", "", 401},
		{"GET", "/api/details/factory", host, "", "", "", "", 401},
		{"GET", "/", host, "wrong-user", "", "", "", 401},
		{"GET", "/", host, strings.Repeat("b", 64), "", "", "", 401},
		{"GET", "/api/details/factory", host, "colleague-as-owner", "", "", "", 401},
		{"GET", "/api/status", host, ownerPassword, "", "", "", 401},
		{"GET", "/", host, password, "", "", "Authorization", 401},
		{"GET", "/", "localhost:8734", password, "", "", "", 403},
		{"GET", "/", "127.0.0.1:8734", password, "", "", "", 403},
		{"GET", "/", "other.runkiri.cloud", password, "", "", "", 403},
		{"GET", "/", host, password, "http://" + host, "", "", 403},
		{"GET", "/", host, password, "null", "", "", 403},
		{"GET", "/", host, password, "https://" + host, "", "Origin", 403},
		{"GET", "/api/status", host, password, "", "cross-site", "", 403},
		{"POST", "/api/status", host, password, "", "", "", 405},
		{"GET", "/api/details/factory", host, password, "", "", "", 404},
		{"GET", "/app.js", host, password, "", "", "", 404},
		{"GET", "/api/status?extra=yes", host, password, "", "", "", 404},
		{"GET", "/api/status?", host, password, "", "", "", 404},
		{"GET", "/api/%73tatus", host, password, "", "", "", 404},
		{"GET", "/", host, password, "", "cross-site", "", 200},
		{"GET", "/style.css", host, password, "", "", "", 200},
		{"GET", "/api/status", host, password, "https://" + host, "same-origin", "", 200},
	} {
		t.Run(tc.method+" "+tc.path+" "+tc.authority, func(t *testing.T) {
			req := httptest.NewRequest(tc.method, "http://"+tc.authority+tc.path, nil)
			req.RemoteAddr = "127.0.0.1:54321"
			req.Header.Set("X-Forwarded-Host", host)
			req.Header.Set("X-Forwarded-For", "127.0.0.1")
			req.Header.Set("X-Forwarded-Proto", "https")
			if tc.auth != "" {
				if tc.auth == "wrong-user" {
					req.SetBasicAuth("other", password)
				} else if tc.auth == "colleague-as-owner" {
					req.SetBasicAuth("owner", password)
				} else {
					req.SetBasicAuth("colleagues", tc.auth)
				}
			}
			if tc.origin != "" {
				req.Header.Set("Origin", tc.origin)
			}
			if tc.duplicate != "" {
				req.Header.Add(tc.duplicate, req.Header.Get(tc.duplicate))
			}
			if tc.fetchSite != "" {
				req.Header.Set("Sec-Fetch-Site", tc.fetchSite)
				req.Header.Set("Sec-Fetch-Mode", "navigate")
				req.Header.Set("Sec-Fetch-Dest", "document")
			}
			w := httptest.NewRecorder()
			before := calls
			handler.ServeHTTP(w, req)
			if w.Code != tc.want {
				t.Fatalf("status %d, want %d: %s", w.Code, tc.want, w.Body)
			}
			if w.Header().Get("Cache-Control") != "no-store" || w.Header().Get("Access-Control-Allow-Origin") != "" ||
				!strings.Contains(w.Header().Get("Content-Security-Policy"), "frame-ancestors 'none'") {
				t.Fatal("missing response safety headers")
			}
			if w.Code == 401 && !strings.HasPrefix(w.Header().Get("WWW-Authenticate"), "Basic ") {
				t.Fatal("missing login challenge")
			}
			if (w.Code != 200 || tc.path == "/style.css") && calls != before {
				t.Fatal("the status feed was read from a denied or static request")
			}
			body := w.Body.String()
			if strings.Contains(body, "PRIVATE_") || strings.Contains(body, "react") {
				t.Fatal("internal content escaped the status-only boundary")
			}
			if w.Code != 200 {
				return
			}
			if tc.path == "/" && (!strings.Contains(body, "</html>") || !strings.Contains(body, "Recorded")) {
				t.Fatal("authenticated HTML did not render the statuses")
			}
			if tc.path == "/api/status" {
				var payload map[string]json.RawMessage
				if json.Unmarshal(w.Body.Bytes(), &payload) != nil || len(payload) != 2 || payload["checkedAt"] == nil {
					t.Fatal("unexpected JSON envelope")
				}
				var cards []map[string]string
				if json.Unmarshal(payload["projects"], &cards) != nil || len(cards) != len(projectIDs) {
					t.Fatal("unexpected project list")
				}
				for i, id := range projectIDs {
					state := "Unknown"
					if id == "factory" {
						state = "Recorded"
					}
					if !reflect.DeepEqual(cards[i], map[string]string{"name": projectNames[id], "state": state}) {
						t.Fatalf("unexpected fields for %s: %#v", id, cards[i])
					}
				}
			}
		})
	}
	for _, route := range []struct{ path, marker string }{
		{"/", "/app.js"}, {"/app.js", "react"}, {"/api/status", "PRIVATE_REVISION"}, {"/api/details/factory", "PRIVATE_MARKDOWN"},
	} {
		req := httptest.NewRequest("GET", "http://"+host+route.path, nil)
		req.Header.Set("Origin", "https://"+host)
		req.SetBasicAuth("owner", ownerPassword)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		if w.Code != 200 || !strings.Contains(w.Body.String(), route.marker) ||
			w.Header().Get("Cache-Control") != "no-store" || w.Header().Get("Vary") != "Authorization" {
			t.Fatalf("owner did not receive local-equivalent route %s (status %d)", route.path, w.Code)
		}
		if route.path == "/api/details/factory" && w.Header().Get("X-Dashboard-Detail-Token") != "PRIVATE_TOKEN" {
			t.Fatal("owner detail token missing")
		}
	}
}

func TestShareConfigInput(t *testing.T) {
	for _, invalid := range []string{"", "localhost", ".runkiri.cloud", "*.runkiri.cloud", "an.example.runkiri.cloud",
		"a.runkiri.cloud:443", "https://a.runkiri.cloud", "a.runkiri.cloud.", "-a.runkiri.cloud", "a-.runkiri.cloud"} {
		if shareHostPattern.MatchString(invalid) {
			t.Fatalf("accepted invalid host %q", invalid)
		}
	}
	if !shareHostPattern.MatchString("factory-01.runkiri.cloud") {
		t.Fatal("rejected exact Kiri hostname")
	}
	dir := t.TempDir()
	path := filepath.Join(dir, "digest")
	digests := [3][sha256.Size]byte{
		sha256.Sum256([]byte("fixture-owner")), sha256.Sum256([]byte("fixture-colleague1")), sha256.Sum256([]byte("fixture-colleague2")),
	}
	ownerHex, firstHex, secondHex := hex.EncodeToString(digests[0][:]), hex.EncodeToString(digests[1][:]), hex.EncodeToString(digests[2][:])
	valid := "vitalii full " + ownerHex + "\ncarl@example.test status " + firstHex + "\njen status " + secondHex + "\n"
	if err := os.WriteFile(path, []byte(valid), 0600); err != nil {
		t.Fatal(err)
	}
	want := map[string]shareAccount{"vitalii": {digests[0], shareFull}, "carl@example.test": {digests[1], shareStatus}, "jen": {digests[2], shareStatus}}
	if got, err := loadShareAccounts(path); err != nil || !reflect.DeepEqual(got, want) {
		t.Fatalf("valid accounts failed: %v", err)
	}
	for _, tc := range []struct {
		raw  string
		mode os.FileMode
	}{
		{valid, 0644}, {"", 0600}, {"not a digest", 0600}, {" " + valid, 0600}, {valid + "\n", 0600},
		{"alice admin " + ownerHex + "\n", 0600}, {"alice full " + ownerHex + "\nalice status " + firstHex + "\n", 0600},
		{"alice full " + ownerHex + "\nbob status " + ownerHex + "\n", 0600},
		{"alice full " + strings.Repeat("0", 64) + "\n", 0600}, {"alice:test status " + firstHex + "\n", 0600},
	} {
		if err := os.WriteFile(path, []byte(tc.raw), 0600); err != nil {
			t.Fatal(err)
		}
		if err := os.Chmod(path, tc.mode); err != nil {
			t.Fatal(err)
		}
		if _, err := loadShareAccounts(path); err == nil {
			t.Fatal("accepted unsafe or invalid account file")
		}
	}

	link := filepath.Join(dir, "link")
	if err := os.Symlink(path, link); err != nil {
		t.Fatal(err)
	}
	for _, invalid := range []string{link, dir, filepath.Join(dir, "missing")} {
		if _, err := loadShareAccounts(invalid); err == nil {
			t.Fatal("accepted non-regular or missing digest")
		}
	}
}

func TestShareDisabled(t *testing.T) {
	for _, method := range []string{"GET", "POST", "OPTIONS"} {
		for _, path := range []string{"/", "/api/status", "/api/details/factory", "/style.css", "/app.js"} {
			w := httptest.NewRecorder()
			r := httptest.NewRequest(method, "http://factory-example.runkiri.cloud"+path, nil)
			r.SetBasicAuth("owner", strings.Repeat("a", 64))
			shareForbidden(w, r)
			if w.Code != 403 || w.Header().Get("WWW-Authenticate") != "" || w.Header().Get("Cache-Control") != "no-store" {
				t.Fatalf("disabled mode is not closed on %s %s", method, path)
			}
		}
	}
}
