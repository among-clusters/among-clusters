package producttls

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/pem"
	"math/big"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestCustomerCATLSAndRotation(t *testing.T) {
	dir := t.TempDir()
	certFile, keyFile := filepath.Join(dir, "tls.crt"), filepath.Join(dir, "tls.key")
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	ca := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "Customer CA"}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour), IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign}
	caDER, err := x509.CreateCertificate(rand.Reader, ca, ca, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	caFile := filepath.Join(dir, "ca.crt")
	os.WriteFile(caFile, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: caDER}), 0600)
	issue := func(serial int64) {
		leafKey, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
		if err != nil {
			t.Fatal(err)
		}
		leaf := &x509.Certificate{SerialNumber: big.NewInt(serial), DNSNames: []string{"example.com"}, IPAddresses: nil, NotBefore: ca.NotBefore, NotAfter: ca.NotAfter, KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}}
		der, err := x509.CreateCertificate(rand.Reader, leaf, ca, &leafKey.PublicKey, key)
		if err != nil {
			t.Fatal(err)
		}
		rawKey, err := x509.MarshalPKCS8PrivateKey(leafKey)
		if err != nil {
			t.Fatal(err)
		}
		os.WriteFile(certFile, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}), 0600)
		os.WriteFile(keyFile, pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: rawKey}), 0600)
	}
	issue(2)
	config, err := ServerConfig(certFile, keyFile)
	if err != nil {
		t.Fatal(err)
	}
	server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.Write([]byte("ok")) }))
	server.TLS = config
	server.StartTLS()
	defer server.Close()
	trusted, err := Client(caFile)
	if err != nil {
		t.Fatal(err)
	}
	transport := trusted.Transport.(*http.Transport)
	transport.TLSClientConfig.ServerName = "example.com"
	check := func(serial int64) {
		transport.CloseIdleConnections()
		res, err := trusted.Get(server.URL)
		if err != nil {
			t.Fatal(err)
		}
		defer res.Body.Close()
		if res.StatusCode != 200 || res.TLS.PeerCertificates[0].SerialNumber.Int64() != serial {
			t.Fatalf("wrong served identity: %v", res.TLS)
		}
	}
	check(2)
	issue(3)
	check(3)
	os.WriteFile(certFile, []byte("incomplete projection"), 0600)
	check(3)
	untrusted, _ := Client("")
	if res, err := untrusted.Get(server.URL); err == nil {
		res.Body.Close()
		t.Fatal("untrusted CA unexpectedly accepted")
	}
	if _, err := Client(filepath.Join(dir, "missing")); err == nil {
		t.Fatal("missing CA accepted")
	}
	if _, err := ServerConfig(certFile, keyFile); err == nil {
		t.Fatal("bad startup identity accepted")
	}
}
func TestRedirectDoesNotForwardEnrollment(t *testing.T) {
	hit := false
	destination := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { hit = true }))
	defer destination.Close()
	redirect := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { http.Redirect(w, r, destination.URL, 302) }))
	defer redirect.Close()
	client, _ := Client("")
	req, _ := http.NewRequest("GET", redirect.URL, nil)
	req.Header.Set("Authorization", "Bearer fixture-only")
	res, err := client.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer res.Body.Close()
	if hit || res.StatusCode != 302 {
		t.Fatal("enrollment redirect followed")
	}
}
