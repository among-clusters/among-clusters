package telemetry

import (
	"bytes"
	"context"
	"io"
	"k8s.io/apimachinery/pkg/util/yaml"
	"os/exec"
	"testing"
	"time"
)

func TestCustomerOwnedHubPublication(t *testing.T) {
	if _, err := exec.LookPath("helm"); err != nil {
		t.Skip("helm renderer required")
	}
	for _, mode := range []string{"default", "disabled"} {
		t.Run(mode, func(t *testing.T) {
			args := []string{"template", "customer", "../../charts/among-clusters-hub", "--namespace", "customer-peering", "--set", "image.digest=sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "--set", "hostname=hub.customer.example"}
			if mode == "disabled" {
				args = append(args, "--set", "publication.enabled=false")
			}
			ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
			defer cancel()
			out, err := exec.CommandContext(ctx, "helm", args...).CombinedOutput()
			if err != nil {
				t.Fatalf("render: %v: %s", err, out)
			}
			decoder := yaml.NewYAMLOrJSONDecoder(bytes.NewReader(out), 4096)
			kinds := map[string]int{}
			for {
				var o map[string]any
				err = decoder.Decode(&o)
				if err == io.EOF {
					break
				}
				if err != nil {
					t.Fatal(err)
				}
				if len(o) > 0 {
					kinds[o["kind"].(string)]++
				}
			}
			if kinds["Deployment"] != 1 || kinds["Service"] != 1 {
				t.Fatal("hub runtime must remain independently installable", kinds)
			}
			for _, kind := range []string{"Certificate", "HTTPRoute", "Ingress"} {
				want := 1
				if mode == "disabled" {
					want = 0
				}
				if kinds[kind] != want {
					t.Fatalf("%s count=%d want=%d", kind, kinds[kind], want)
				}
			}
		})
	}
}

func TestCustomerGatewayPolicyBoundaries(t *testing.T) {
	if _, err := exec.LookPath("helm"); err != nil {
		t.Skip("helm renderer required")
	}
	args := []string{"template", "customer", "../../charts/among-clusters-agent", "--set", "image.digest=sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "--set", "clusterID=customer-a", "--set", "tenant=customer", "--set", "trustDomain=a.customer.example", "--set", "gateway.peerBundleSecret=customer-bundle", "--set-json", `gateway.imports=[{"name":"peer-http","port":18080,"listen":":18080","serviceIdentity":"spiffe://b.customer.example/ns/default/service/http","expectedSPIFFEID":"spiffe://b.customer.example/cluster/b"}]`, "--set-json", `gateway.importsAllowedFrom=[{"namespaceSelector":{"matchLabels":{"kubernetes.io/metadata.name":"customer-apps"}}}]`, "--set-json", `gateway.exportEgress=[{"to":[{"namespaceSelector":{"matchLabels":{"kubernetes.io/metadata.name":"customer-apps"}}}],"ports":[{"protocol":"TCP","port":8080}]}]`}
	out, err := exec.Command("helm", args...).CombinedOutput()
	if err != nil {
		t.Fatalf("render: %v %s", err, out)
	}
	decoder := yaml.NewYAMLOrJSONDecoder(bytes.NewReader(out), 4096)
	for {
		var o map[string]any
		err = decoder.Decode(&o)
		if err == io.EOF {
			t.Fatal("gateway policy absent")
		}
		if err != nil {
			t.Fatal(err)
		}
		if o["kind"] == "Deployment" && o["metadata"].(map[string]any)["name"] == "among-clusters-agent" {
			if o["spec"].(map[string]any)["strategy"].(map[string]any)["type"] != "Recreate" {
				t.Fatal("identity Agent must have a single writer during upgrades")
			}
		}
		if o["kind"] != "NetworkPolicy" {
			continue
		}
		meta := o["metadata"].(map[string]any)
		if meta["name"] != "among-clusters-gateway" {
			continue
		}
		spec := o["spec"].(map[string]any)
		ingress := spec["ingress"].([]any)
		if len(ingress) != 1 {
			t.Fatal("unexpected gateway listener exposure", ingress)
		}
		rule := ingress[0].(map[string]any)
		from := rule["from"].([]any)[0].(map[string]any)
		ns := from["namespaceSelector"].(map[string]any)["matchLabels"].(map[string]any)
		if ns["kubernetes.io/metadata.name"] != "customer-apps" {
			t.Fatal("consumer boundary not configured", from)
		}
		found := false
		for _, e := range spec["egress"].([]any) {
			for _, p := range e.(map[string]any)["ports"].([]any) {
				port := p.(map[string]any)
				if port["port"] == float64(8080) {
					found = true
				}
			}
		}
		if !found {
			t.Fatal("explicit HTTP export egress omitted")
		}
		break
	}
}

func TestAgentServiceNamespaceScopesRBACAndKeepsDefault(t *testing.T) {
	if _, err := exec.LookPath("helm"); err != nil {
		t.Skip("helm renderer required")
	}
	for _, scope := range []string{"", "customer-apps"} {
		args := []string{"template", "customer", "../../charts/among-clusters-agent", "--namespace", "agent-runtime", "--set", "image.digest=sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "--set", "clusterID=customer-a", "--set", "tenant=customer", "--set", "trustDomain=a.customer.example", "--set", "gateway.enabled=false", "--set", "serviceDiscovery.namespace=" + scope}
		raw, err := exec.Command("helm", args...).CombinedOutput()
		if err != nil {
			t.Fatalf("render: %v %s", err, raw)
		}
		decoder := yaml.NewYAMLOrJSONDecoder(bytes.NewReader(raw), 4096)
		foundRole, foundBinding, foundEnv := false, false, false
		for {
			var d map[string]any
			err := decoder.Decode(&d)
			if err == io.EOF {
				break
			}
			if err != nil {
				t.Fatal(err)
			}
			if len(d) == 0 {
				continue
			}
			meta := d["metadata"].(map[string]any)
			kind := d["kind"].(string)
			if meta["name"] == "among-clusters-agent-observer" {
				expectedRole, expectedBinding := "ClusterRole", "ClusterRoleBinding"
				if scope != "" {
					expectedRole, expectedBinding = "Role", "RoleBinding"
					if meta["namespace"] != scope {
						t.Fatal("RBAC escaped selected namespace", d)
					}
				}
				if kind == expectedRole {
					foundRole = true
				}
				if kind == expectedBinding {
					foundBinding = true
					ref := d["roleRef"].(map[string]any)
					if ref["kind"] != expectedRole {
						t.Fatal("wrong binding kind", d)
					}
					subjects := d["subjects"].([]any)
					if subjects[0].(map[string]any)["namespace"] != "agent-runtime" {
						t.Fatal("wrong identity namespace", d)
					}
				}
				if kind != expectedRole && kind != expectedBinding {
					t.Fatal("unexpected inventory privilege kind", d)
				}
			}
			if kind == "Deployment" && meta["name"] == "among-clusters-agent" {
				spec := d["spec"].(map[string]any)["template"].(map[string]any)["spec"].(map[string]any)
				container := spec["containers"].([]any)[0].(map[string]any)
				for _, item := range container["env"].([]any) {
					e := item.(map[string]any)
					if e["name"] == "SERVICE_NAMESPACE" {
						foundEnv = true
						if e["value"] != scope {
							t.Fatal("runtime namespace differs from RBAC", e)
						}
					}
				}
			}
		}
		if !foundRole || !foundBinding || !foundEnv {
			t.Fatalf("scope %q incomplete: role=%v binding=%v env=%v", scope, foundRole, foundBinding, foundEnv)
		}
	}
}
