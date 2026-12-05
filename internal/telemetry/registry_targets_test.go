package telemetry

import (
	"os"
	"os/exec"
	"strings"
	"testing"
)

func TestPublicationTargetsFollowRepositoryOwner(t *testing.T) {
	for _, tc := range []struct {
		repository, want string
		valid            bool
	}{
		{"pillars-infra/among-clusters", "image=ghcr.io/pillars-infra/among-clusters\ncharts=ghcr.io/pillars-infra/charts\n", true},
		{"Pillars-Infra/Among-Clusters", "image=ghcr.io/pillars-infra/among-clusters\ncharts=ghcr.io/pillars-infra/charts\n", true},
		{"owner/repo;echo injected", "", false}, {"https://example.invalid/repo", "", false}, {"", "", false},
	} {
		cmd := exec.Command("bash", "../../scripts/registry-targets.sh")
		env := []string{}
		for _, value := range os.Environ() {
			if !strings.HasPrefix(value, "GITHUB_REPOSITORY=") {
				env = append(env, value)
			}
		}
		cmd.Env = append(env, "GITHUB_REPOSITORY="+tc.repository)
		out, err := cmd.Output()
		if (err == nil) != tc.valid || string(out) != tc.want {
			t.Fatalf("repository %q: output=%q err=%v", tc.repository, out, err)
		}
	}
}
