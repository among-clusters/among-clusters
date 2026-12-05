package main

import (
	"context"
	"errors"
	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/client-go/kubernetes/fake"
	ktesting "k8s.io/client-go/testing"
	"testing"
)

func TestServiceDiscoveryNamespaceAndDefaultCompatibility(t *testing.T) {
	service := func(namespace, name string) *corev1.Service {
		return &corev1.Service{ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: namespace, Labels: map[string]string{"peering.re8ch.com/advertise": "true"}, Annotations: map[string]string{"peering.re8ch.com/protocol": "http", "peering.re8ch.com/service-class": "web", "peering.re8ch.com/policy-ref": "owner", "peering.re8ch.com/target-peers": "peer"}}, Spec: corev1.ServiceSpec{Ports: []corev1.ServicePort{{Name: "http", Port: 8080}}}}
	}
	for _, row := range []struct {
		scope string
		count int
	}{{"tenant-a", 1}, {"", 2}} {
		client := fake.NewSimpleClientset(service("tenant-a", "one"), service("tenant-b", "two"))
		a := &agent{client: client, serviceNamespace: row.scope}
		found, err := a.advertisedServices(context.Background())
		if err != nil {
			t.Fatal(err)
		}
		if len(found) != row.count {
			t.Fatalf("scope %q returned %d services", row.scope, len(found))
		}
		if row.scope != "" && found[0].Namespace != row.scope {
			t.Fatalf("other namespace escaped scope: %#v", found)
		}
	}
}
func TestHeartbeatUsesSameInventoryNamespace(t *testing.T) {
	for _, scope := range []string{"tenant-a", ""} {
		client := fake.NewSimpleClientset()
		sentinel := errors.New("fixture inventory stops before sending")
		seen := false
		client.PrependReactor("list", "services", func(action ktesting.Action) (bool, runtime.Object, error) {
			seen = true
			if action.GetNamespace() != scope {
				t.Fatalf("heartbeat queried %q instead of %q", action.GetNamespace(), scope)
			}
			return true, nil, sentinel
		})
		a := &agent{client: client, serviceNamespace: scope}
		if !errors.Is(a.heartbeat(context.Background()), sentinel) || !seen {
			t.Fatal("expected scoped inventory query")
		}
	}
}
func TestServiceNamespaceValidation(t *testing.T) {
	for _, scope := range []string{"", "tenant-a"} {
		if err := validateServiceNamespace(scope); err != nil {
			t.Fatal(err)
		}
	}
	for _, scope := range []string{"*", "../other", "Tenant", "other/namespace", "space name"} {
		if validateServiceNamespace(scope) == nil {
			t.Fatalf("accepted invalid namespace %q", scope)
		}
	}
}
