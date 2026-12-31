//go:build unix

package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeStub(t *testing.T, dir, name, body string) {
	t.Helper()
	path := filepath.Join(dir, name)
	if err := os.WriteFile(path, []byte("#!/bin/sh\n"+body+"\n"), 0755); err != nil {
		t.Fatal(err)
	}
}

func decode(t *testing.T, rec *httptest.ResponseRecorder) map[string]string {
	t.Helper()
	var got map[string]string
	if err := json.Unmarshal(rec.Body.Bytes(), &got); err != nil {
		t.Fatalf("bad JSON %q: %v", rec.Body.String(), err)
	}
	return got
}

func TestStatusEndpointUsesEngine(t *testing.T) {
	dir := t.TempDir()
	writeStub(t, dir, "python3", `echo '{"last_scn": 42}'`)
	t.Setenv("PATH", dir+string(os.PathListSeparator)+os.Getenv("PATH"))

	h := newHandler()
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/status", nil))

	got := decode(t, rec)
	if got["status"] != "ok" {
		t.Fatalf("status = %q, want ok (body %s)", got["status"], rec.Body.String())
	}
	if got["output"] != `{"last_scn": 42}` {
		t.Fatalf("output = %q", got["output"])
	}
}

func TestServiceEndpoints(t *testing.T) {
	dir := t.TempDir()
	logFile := filepath.Join(dir, "calls.log")
	writeStub(t, dir, "sudo", `printf '%s\n' "$*" >> "`+logFile+`"
shift
exec "$@"`)
	writeStub(t, dir, "systemctl", `if [ "$1" = "is-active" ]; then
  echo active
  exit 0
fi
echo ok "$@"`)
	t.Setenv("PATH", dir+string(os.PathListSeparator)+os.Getenv("PATH"))
	t.Setenv("ORAPGSTREAM_SERVICE", "orapgstream")

	h := newHandler()

	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/service", nil))
	got := decode(t, rec)
	if got["service"] != "orapgstream" || got["state"] != "active" {
		t.Fatalf("service state = %v", got)
	}

	for _, action := range []string{"start", "stop", "restart"} {
		rec = httptest.NewRecorder()
		h.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, "/api/service/"+action, nil))
		got = decode(t, rec)
		if got["action"] != action || got["result"] != "ok" {
			t.Fatalf("%s result = %v", action, got)
		}
	}

	data, err := os.ReadFile(logFile)
	if err != nil {
		t.Fatal(err)
	}
	calls := string(data)
	for _, action := range []string{"start", "stop", "restart"} {
		want := "-n systemctl " + action + " orapgstream"
		if !strings.Contains(calls, want) {
			t.Fatalf("missing call %q in:\n%s", want, calls)
		}
	}

	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, "/api/service/badaction", nil))
	if rec.Code != http.StatusBadRequest {
		t.Fatalf("bad action code = %d, want 400", rec.Code)
	}

	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/service/start", nil))
	if rec.Code != http.StatusMethodNotAllowed {
		t.Fatalf("GET action code = %d, want 405", rec.Code)
	}
}
