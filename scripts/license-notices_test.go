package main

import (
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"
	"testing"
)

func TestCopyKeepsUpstreamLicenseAndNoticeBytes(t *testing.T) {
	src := t.TempDir()
	out := filepath.Join(t.TempDir(), "copied")
	license := []byte("Upstream copyright\nLicense text must remain unchanged.\n")
	notice := []byte("Required upstream attribution\n")
	for name, body := range map[string][]byte{"LICENSE": license, "NOTICE": notice, "README.md": []byte("not a license notice")} {
		if err := os.WriteFile(filepath.Join(src, name), body, 0644); err != nil {
			t.Fatal(err)
		}
	}
	rows, err := copyNotices(module{"example.org/upstream", "v1.2.3", src}, out)
	if err != nil {
		t.Fatal(err)
	}
	if len(rows) != 2 {
		t.Fatalf("want license and notice, got %d", len(rows))
	}
	for _, row := range rows {
		b, err := os.ReadFile(filepath.Join(out, filepath.FromSlash(row.File)))
		if err != nil {
			t.Fatal(err)
		}
		sum := sha256.Sum256(b)
		if hex.EncodeToString(sum[:]) != row.SHA256 {
			t.Fatal("copied license hash mismatch")
		}
		expected := license
		if filepath.Base(row.File) == "NOTICE" {
			expected = notice
		}
		if string(b) != string(expected) {
			t.Fatal("upstream text changed")
		}
	}
}
func TestNoticeAloneDoesNotMasqueradeAsLicenseGrant(t *testing.T) {
	src := t.TempDir()
	if err := os.WriteFile(filepath.Join(src, "NOTICE"), []byte("copyright attribution only"), 0644); err != nil {
		t.Fatal(err)
	}
	if _, err := copyNotices(module{"example.org/review", "v1", src}, t.TempDir()); err == nil {
		t.Fatal("missing upstream license needs explicit review")
	}
}
