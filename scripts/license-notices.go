// Build-time license collection only; it is not included in runtime executables.
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
)

type module struct{ Path, Version, Dir string }
type dependency struct {
	Standard bool
	Module   *module
}
type notice struct {
	Module  string `json:"module"`
	Version string `json:"version"`
	File    string `json:"file"`
	SHA256  string `json:"sha256"`
}

func copyNotices(m module, output string) ([]notice, error) {
	entries, err := os.ReadDir(m.Dir)
	if err != nil {
		return nil, err
	}
	var result []notice
	hasLicense := false
	for _, e := range entries {
		upper := strings.ToUpper(e.Name())
		if !(upper == "LICENSE" || strings.HasPrefix(upper, "LICENSE.") || strings.HasPrefix(upper, "LICENSE-") || upper == "COPYING" || strings.HasPrefix(upper, "COPYING.") || upper == "NOTICE" || strings.HasPrefix(upper, "NOTICE.") || upper == "COPYRIGHT" || upper == "PATENTS" || upper == "AUTHORS" || upper == "CONTRIBUTORS") {
			continue
		}
		info, err := e.Info()
		// Toolchain packaging (e.g. Homebrew) can link its own license. Module
		// archives remain restricted to regular files; Go's root is trusted.
		if m.Path == "Go" && e.Type()&os.ModeSymlink != 0 {
			info, err = os.Stat(filepath.Join(m.Dir, e.Name()))
		}
		if err != nil {
			return nil, err
		}
		if !info.Mode().IsRegular() {
			continue
		}
		if info.Size() > 2<<20 {
			return nil, fmt.Errorf("oversized license notice: %s", m.Path)
		}
		if strings.HasPrefix(upper, "LICENSE") || strings.HasPrefix(upper, "COPYING") {
			hasLicense = true
		}
		body, err := os.ReadFile(filepath.Join(m.Dir, e.Name()))
		if err != nil {
			return nil, err
		}
		dir := filepath.Join(output, strings.ReplaceAll(m.Path, "/", "_")+"@"+m.Version)
		if err = os.MkdirAll(dir, 0755); err != nil {
			return nil, err
		}
		path := filepath.Join(dir, e.Name())
		if err = os.WriteFile(path, body, 0644); err != nil {
			return nil, err
		}
		sum := sha256.Sum256(body)
		rel, err := filepath.Rel(output, path)
		if err != nil {
			return nil, err
		}
		result = append(result, notice{m.Path, m.Version, filepath.ToSlash(rel), hex.EncodeToString(sum[:])})
	}
	if !hasLicense {
		// Homebrew places Go's LICENSE one level above GOROOT. Never perform
		// parent lookup for third-party modules or arbitrary source trees.
		parent := filepath.Dir(m.Dir)
		if m.Path == "Go" && parent != m.Dir {
			if info, err := os.Stat(filepath.Join(parent, "LICENSE")); err == nil && info.Mode().IsRegular() {
				extra, err := copyNotices(module{m.Path, m.Version, parent}, output)
				if err != nil {
					return nil, err
				}
				return append(result, extra...), nil
			}
		}
		return nil, fmt.Errorf("module root has no license/notice file: %s@%s; explicit upstream review required", m.Path, m.Version)
	}
	return result, nil
}
func collect(output, goos, goarch string) error {
	if _, err := os.Lstat(output); !os.IsNotExist(err) {
		return fmt.Errorf("license output must be new")
	}
	if err := os.MkdirAll(output, 0755); err != nil {
		return err
	}
	cmd := exec.Command("go", "list", "-deps", "-json", "./cmd/hub", "./cmd/agent", "./cmd/gateway", "./cmd/broker", "./cmd/migrate")
	cmd.Env = append(os.Environ(), "CGO_ENABLED=0", "GOOS="+goos, "GOARCH="+goarch)
	data, err := cmd.Output()
	if err != nil {
		return fmt.Errorf("resolve exact runtime build dependencies: %w", err)
	}
	modules := map[string]module{}
	decoder := json.NewDecoder(bytes.NewReader(data))
	for {
		var d dependency
		if err = decoder.Decode(&d); err == io.EOF {
			break
		} else if err != nil {
			return err
		}
		if d.Module != nil && d.Module.Version != "" && d.Module.Dir != "" {
			modules[d.Module.Path] = *d.Module
		}
	}
	var rows []notice
	for _, m := range modules {
		files, err := copyNotices(m, output)
		if err != nil {
			return err
		}
		rows = append(rows, files...)
	}
	goroot, err := exec.Command("go", "env", "GOROOT").Output()
	if err != nil {
		return err
	}
	stdlib := module{"Go", runtime.Version(), strings.TrimSpace(string(goroot))}
	files, err := copyNotices(stdlib, output)
	if err != nil {
		return err
	}
	rows = append(rows, files...)
	sort.Slice(rows, func(i, j int) bool {
		if rows[i].Module == rows[j].Module {
			return rows[i].File < rows[j].File
		}
		return rows[i].Module < rows[j].Module
	})
	encoded, err := json.MarshalIndent(rows, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(filepath.Join(output, "manifest.json"), append(encoded, '\n'), 0644)
}
func main() {
	out := flag.String("output", "", "new license output directory")
	goos := flag.String("target-os", runtime.GOOS, "runtime OS")
	arch := flag.String("target-arch", runtime.GOARCH, "runtime architecture")
	flag.Parse()
	if *out == "" {
		fmt.Fprintln(os.Stderr, "--output is required")
		os.Exit(1)
	}
	if err := collect(*out, *goos, *arch); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
