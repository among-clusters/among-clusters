package telemetry

import (
	"bytes"
	"encoding/json"
	"io"
	"k8s.io/apimachinery/pkg/util/yaml"
	"os"
	"os/exec"
	"strings"
	"testing"
)

// This opt-in test mutates only a named namespace on an explicitly selected
// disposable kind target. It covers API defaults which render-only tests miss.
func TestCustomerAgentStrategyUpgradeOnAPIServer(t *testing.T) {
	config, context := os.Getenv("AMONG_CUSTOMER_TEST_KUBECONFIG"), os.Getenv("AMONG_CUSTOMER_TEST_CONTEXT")
	if config == "" || !strings.HasPrefix(context, "kind-") {
		t.Skip("explicit disposable kind target required")
	}
	kube := []string{"--kubeconfig", config, "--context", context}
	run := func(data []byte, args ...string) []byte {
		t.Helper()
		cmd := exec.Command("kubectl", append(kube, args...)...)
		cmd.Stdin = bytes.NewReader(data)
		out, err := cmd.CombinedOutput()
		if err != nil {
			t.Fatalf("kubectl %v: %v: %s", args, err, out)
		}
		return out
	}
	ns := "customer-agent-strategy-preflight"
	run(nil, "create", "namespace", ns)
	defer exec.Command("kubectl", append(kube, "delete", "namespace", ns, "--ignore-not-found")...).Run()
	out, err := exec.Command("helm", "template", "customer", "../../charts/among-clusters-agent", "--namespace", ns, "--set", "clusterID=customer-a", "--set", "tenant=customer", "--set", "trustDomain=a.customer.example", "--set", "gateway.enabled=false", "--set", "image.digest=sha256:7bb692d733b106e7bddbc3d428c68625b53b180dfd6a58c051efc0ff88193814").CombinedOutput()
	if err != nil {
		t.Fatalf("helm: %v: %s", err, out)
	}
	decoder := yaml.NewYAMLOrJSONDecoder(bytes.NewReader(out), 4096)
	var desired map[string]any
	for {
		var obj map[string]any
		err = decoder.Decode(&obj)
		if err == io.EOF {
			break
		}
		if err != nil {
			t.Fatal(err)
		}
		if obj["kind"] == "Deployment" {
			desired = obj
			break
		}
	}
	if desired == nil {
		t.Fatal("Agent Deployment absent")
	}
	desired["metadata"].(map[string]any)["annotations"] = map[string]any{"meta.helm.sh/release-name": "customer-preflight", "meta.helm.sh/release-namespace": ns}
	spec := desired["spec"].(map[string]any)
	spec["replicas"] = float64(0) // no runtime credentials or image pull needed
	currentBytes, _ := json.Marshal(desired)
	var current map[string]any
	_ = json.Unmarshal(currentBytes, &current)
	current["spec"].(map[string]any)["strategy"] = map[string]any{"type": "RollingUpdate"}
	currentBytes, _ = json.Marshal(current)
	args := []string{"apply", "--server-side", "--field-manager=customer-upgrade-preflight", "-n", ns, "-f", "-"}
	run(currentBytes, args...)
	before := run(nil, "get", "deployment", "among-clusters-agent", "-n", ns, "-o", "json")
	var original map[string]any
	_ = json.Unmarshal(before, &original)
	uid := original["metadata"].(map[string]any)["uid"].(string)
	migration := []string{"../../operations/migrate-agent-strategy.py", "--kubeconfig", config, "--context", context, "--namespace", ns, "--release", "customer-preflight", "--receipt", t.TempDir() + "/migration.json"}
	out, err = exec.Command("python3", migration...).CombinedOutput()
	if err != nil {
		t.Fatalf("prepare migration: %v: %s", err, out)
	}
	rejected := append(append([]string{}, migration...), "--apply", "--expected-uid", "another-deployment")
	if exec.Command("python3", rejected...).Run() == nil {
		t.Fatal("foreign UID accepted")
	}
	applied := append(append([]string{}, migration...), "--apply", "--expected-uid", uid)
	out, err = exec.Command("python3", applied...).CombinedOutput()
	if err != nil {
		t.Fatalf("apply migration: %v: %s", err, out)
	}
	desiredBytes, _ := json.Marshal(desired)
	run(desiredBytes, args...)
	live := run(nil, "get", "deployment", "among-clusters-agent", "-n", ns, "-o", "json")
	var result map[string]any
	_ = json.Unmarshal(live, &result)
	strategy := result["spec"].(map[string]any)["strategy"].(map[string]any)
	if strategy["type"] != "Recreate" || strategy["rollingUpdate"] != nil {
		t.Fatalf("old API defaults survived upgrade: %#v", strategy)
	}
}
