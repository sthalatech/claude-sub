package main

import (
	"os"
	"path/filepath"
	"testing"
)

// A code copied from claude.com survives a service restart: the PKCE verifier
// must actually reach pending.json (unexported struct fields used to marshal
// as {}, which silently stranded every in-flight sign-in).
func TestLoginStorePersistsVerifier(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "pending.json")

	l := newLoginStore(path)
	l.put("state-1", "verifier-1")
	b, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read pending.json: %v", err)
	}
	if len(b) < len(`"verifier-1"`) || !contains(string(b), "verifier-1") {
		t.Fatalf("pending.json lost the verifier: %s", b)
	}

	l2 := newLoginStore(path)
	got, ok := l2.take("state-1")
	if !ok || got != "verifier-1" {
		t.Fatalf("take after reload = %q, %v", got, ok)
	}
}

// A pasted bare code (no state) matches the newest pending session, and a
// session can only be exchanged once.
func TestLoginStoreBareCodeAndSingleUse(t *testing.T) {
	l := newLoginStore("")
	l.put("s1", "v1")
	if got, ok := l.take(""); !ok || got != "v1" {
		t.Fatalf("bare code take = %q, %v", got, ok)
	}
	if _, ok := l.take("s1"); ok {
		t.Fatal("session was reusable after being taken")
	}
	l.put("s2", "v2")
	l.put("s3", "v3")
	if _, ok := l.take("nope"); ok {
		t.Fatal("unknown state matched by guessing another session")
	}
	if got, ok := l.take("s3"); !ok || got != "v3" {
		t.Fatalf("exact state take = %q, %v", got, ok)
	}
}

func contains(s, sub string) bool {
	for i := 0; i+len(sub) <= len(s); i++ {
		if s[i:i+len(sub)] == sub {
			return true
		}
	}
	return false
}
