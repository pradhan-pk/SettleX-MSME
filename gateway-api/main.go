package main

import (
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"log"
	"math"
	"net/http"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/hyperledger/fabric-gateway/pkg/client"
	"github.com/hyperledger/fabric-gateway/pkg/hash"
	"github.com/hyperledger/fabric-gateway/pkg/identity"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/status"
)

const (
	defaultCryptoRoot = "/Users/pradhan/Documents/Codes/SettleX-MSME/drunix/drunix-network/test-network/organizations/peerOrganizations"
	defaultChannel    = "settlexchannel"
	defaultChaincode  = "settlex-cc"
)

type OrgGateway struct {
	Name        string
	MSPID       string
	Endpoint    string
	GatewayPeer string
	Conn        *grpc.ClientConn
	Gateway     *client.Gateway
	Network     *client.Network
}

type Server struct {
	orgs        map[string]*OrgGateway
	channelName string
	ccName      string
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

func firstFileInDir(dir string) (string, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return "", err
	}
	for _, e := range entries {
		if !e.IsDir() && !strings.HasPrefix(e.Name(), ".") {
			return filepath.Join(dir, e.Name()), nil
		}
	}
	return "", fmt.Errorf("no files found in %s", dir)
}

func detectTLSServerName(peerDir, fallback string) string {
	serverCertPath := filepath.Join(peerDir, "tls", "server.crt")
	pemBytes, err := os.ReadFile(serverCertPath)
	if err != nil {
		return fallback
	}
	block, _ := pem.Decode(pemBytes)
	if block == nil {
		return fallback
	}
	cert, err := x509.ParseCertificate(block.Bytes)
	if err != nil || len(cert.DNSNames) == 0 {
		return fallback
	}
	return cert.DNSNames[0]
}

func connectOrg(name, mspID, domain, endpoint, overridePeer, cryptoRoot, channelName string) (*OrgGateway, error) {
	orgBase := filepath.Join(cryptoRoot, domain)

	// Locate peer directory (peer0.<domain> or lp1.<domain>)
	peersRoot := filepath.Join(orgBase, "peers")
	peerDir := filepath.Join(peersRoot, "peer0."+domain)
	if _, err := os.Stat(peerDir); err != nil {
		entries, readErr := os.ReadDir(peersRoot)
		if readErr != nil || len(entries) == 0 {
			return nil, fmt.Errorf("cannot locate peer dir under %s", peersRoot)
		}
		peerDir = filepath.Join(peersRoot, entries[0].Name())
	}

	tlsCertPath := filepath.Join(peerDir, "tls", "ca.crt")
	if _, err := os.Stat(tlsCertPath); err != nil {
		tlsCertPath = filepath.Join(orgBase, "tlsca", "tlsca."+domain+"-cert.pem")
	}
	tlsPEM, err := os.ReadFile(tlsCertPath)
	if err != nil {
		return nil, fmt.Errorf("read TLS CA cert (%s): %w", tlsCertPath, err)
	}
	cert, err := identity.CertificateFromPEM(tlsPEM)
	if err != nil {
		return nil, fmt.Errorf("parse TLS CA cert: %w", err)
	}
	certPool := x509.NewCertPool()
	certPool.AddCert(cert)

	gatewayPeer := overridePeer
	if gatewayPeer == "" {
		gatewayPeer = detectTLSServerName(peerDir, "peer0."+domain)
	}

	creds := credentials.NewClientTLSFromCert(certPool, gatewayPeer)
	grpcConn, err := grpc.NewClient(endpoint, grpc.WithTransportCredentials(creds))
	if err != nil {
		return nil, fmt.Errorf("grpc dial %s: %w", endpoint, err)
	}

	// Load Admin identity (ensures full read/write + private data permissions)
	userBase := filepath.Join(orgBase, "users", "Admin@"+domain, "msp")
	if _, err := os.Stat(userBase); err != nil {
		userBase = filepath.Join(orgBase, "users", "User1@"+domain, "msp")
	}

	signCertPath, err := firstFileInDir(filepath.Join(userBase, "signcerts"))
	if err != nil {
		return nil, fmt.Errorf("find signcert in %s: %w", userBase, err)
	}
	signCertPEM, err := os.ReadFile(signCertPath)
	if err != nil {
		return nil, err
	}
	signCert, err := identity.CertificateFromPEM(signCertPEM)
	if err != nil {
		return nil, err
	}
	id, err := identity.NewX509Identity(mspID, signCert)
	if err != nil {
		return nil, err
	}

	keyPath, err := firstFileInDir(filepath.Join(userBase, "keystore"))
	if err != nil {
		return nil, fmt.Errorf("find private key in %s: %w", userBase, err)
	}
	keyPEM, err := os.ReadFile(keyPath)
	if err != nil {
		return nil, err
	}
	privKey, err := identity.PrivateKeyFromPEM(keyPEM)
	if err != nil {
		return nil, err
	}
	sign, err := identity.NewPrivateKeySign(privKey)
	if err != nil {
		return nil, err
	}

	gw, err := client.Connect(
		id,
		client.WithSign(sign),
		client.WithHash(hash.SHA256),
		client.WithClientConnection(grpcConn),
		client.WithEvaluateTimeout(10*time.Second),
		client.WithEndorseTimeout(20*time.Second),
		client.WithSubmitTimeout(15*time.Second),
		client.WithCommitStatusTimeout(30*time.Second),
	)
	if err != nil {
		grpcConn.Close()
		return nil, fmt.Errorf("connect fabric gateway (%s): %w", name, err)
	}

	log.Printf("[OK] Connected %s (%s) -> Lite Peer %s (TLS SNI: %s)", name, mspID, endpoint, gatewayPeer)
	return &OrgGateway{
		Name:        name,
		MSPID:       mspID,
		Endpoint:    endpoint,
		GatewayPeer: gatewayPeer,
		Conn:        grpcConn,
		Gateway:     gw,
		Network:     gw.GetNetwork(channelName),
	}, nil
}

func (s *Server) contract(orgName, contractName string) (*client.Contract, error) {
	org, ok := s.orgs[strings.ToLower(orgName)]
	if !ok {
		return nil, fmt.Errorf("unknown org %q (use org1 or org2)", orgName)
	}
	return org.Network.GetContractWithName(s.ccName, contractName), nil
}

func formatGatewayErr(err error) string {
	var commitErr *client.CommitError
	var statusErr *client.CommitStatusError
	var endorseErr *client.EndorseError
	var submitErr *client.SubmitError

	switch {
	case errors.As(err, &endorseErr):
		return fmt.Sprintf("EndorseError: %s | details: %v", endorseErr.Error(), status.Convert(endorseErr).Details())
	case errors.As(err, &submitErr):
		return fmt.Sprintf("SubmitError: %s", submitErr.Error())
	case errors.As(err, &commitErr):
		return fmt.Sprintf("CommitError (TxID=%s, Code=%s): %s", commitErr.TransactionID, commitErr.Code.String(), commitErr.Error())
	case errors.As(err, &statusErr):
		return fmt.Sprintf("CommitStatusError (TxID=%s): %s", statusErr.TransactionID, statusErr.Error())
	default:
		return err.Error()
	}
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Access-Control-Allow-Origin", "*")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

func (s *Server) handleHealth(w http.ResponseWriter, r *http.Request) {
	info := map[string]any{
		"status":    "ok",
		"channel":   s.channelName,
		"chaincode": s.ccName,
		"orgs": map[string]any{
			"org1": map[string]string{"msp": s.orgs["org1"].MSPID, "lite_peer": s.orgs["org1"].Endpoint, "sni": s.orgs["org1"].GatewayPeer},
			"org2": map[string]string{"msp": s.orgs["org2"].MSPID, "lite_peer": s.orgs["org2"].Endpoint, "sni": s.orgs["org2"].GatewayPeer},
		},
	}
	writeJSON(w, http.StatusOK, info)
}

func (s *Server) handleMint(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Org            string  `json:"org"`
		GSTIN          string  `json:"exporter_gstin"`
		ShippingBillNo string  `json:"shipping_bill_no"`
		IRN            string  `json:"invoice_irn"`
		AmountUSD      float64 `json:"amount_usd"`
		MaturityDate   string  `json:"maturity_date"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}
	if req.Org == "" {
		req.Org = "org1"
	}

	c, err := s.contract(req.Org, "InvoiceRWAContract")
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}

	start := time.Now()
	res, err := c.SubmitTransaction(
		"MintExportInvoice",
		req.GSTIN,
		req.ShippingBillNo,
		req.IRN,
		fmt.Sprintf("%.2f", req.AmountUSD),
		req.MaturityDate,
	)
	elapsed := time.Since(start).Milliseconds()
	if err != nil {
		writeJSON(w, http.StatusConflict, map[string]any{
			"status":     "rejected",
			"latency_ms": elapsed,
			"error":      formatGatewayErr(err),
		})
		return
	}

	var parsed any
	_ = json.Unmarshal(res, &parsed)
	writeJSON(w, http.StatusOK, map[string]any{
		"status":     "committed",
		"latency_ms": elapsed,
		"org":        req.Org,
		"invoice":    parsed,
	})
}

func (s *Server) handleGetAllInvoices(w http.ResponseWriter, r *http.Request) {
	org := r.URL.Query().Get("org")
	if org == "" {
		org = "org1"
	}
	c, err := s.contract(org, "InvoiceRWAContract")
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}
	start := time.Now()
	res, err := c.EvaluateTransaction("GetAllInvoices")
	elapsed := time.Since(start).Milliseconds()
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": formatGatewayErr(err)})
		return
	}

	var invoices []any
	if len(res) > 0 {
		_ = json.Unmarshal(res, &invoices)
	}
	if invoices == nil {
		invoices = []any{}
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"latency_ms": elapsed,
		"count":      len(invoices),
		"invoices":   invoices,
	})
}

func (s *Server) handleSubmitPrivateBid(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Org            string  `json:"org"`
		GSTIN          string  `json:"exporter_gstin"`
		ShippingBillNo string  `json:"shipping_bill_no"`
		IRN            string  `json:"invoice_irn"`
		BidID          string  `json:"bid_id"`
		FXRateINR      float64 `json:"fx_rate_inr"`
		DiscountBps    int     `json:"discount_bps"`
		BuyerName      string  `json:"buyer_name"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}
	if req.Org == "" {
		req.Org = "org2" // Citi FX Treasury
	}

	c, err := s.contract(req.Org, "ConfidentialFXContract")
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}

	transientPayload, _ := json.Marshal(map[string]any{
		"bid_id":       req.BidID,
		"fx_rate_inr":  req.FXRateINR,
		"discount_bps": req.DiscountBps,
		"buyer_name":   req.BuyerName,
	})

	start := time.Now()
	res, err := c.Submit(
		"SubmitPrivateBid",
		client.WithArguments(req.GSTIN, req.ShippingBillNo, req.IRN),
		client.WithTransient(map[string][]byte{"bid": transientPayload}),
	)
	elapsed := time.Since(start).Milliseconds()
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]any{
			"status":     "rejected",
			"latency_ms": elapsed,
			"error":      formatGatewayErr(err),
		})
		return
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"status":         "committed_private_keydb",
		"latency_ms":     elapsed,
		"org":            req.Org,
		"bid_id":         req.BidID,
		"bid_sha256":     string(res),
		"storage_engine": "KeyDB Transient Private Data Collection (collectionCitiExporterFX)",
	})
}

func (s *Server) handleReadPrivateBid(w http.ResponseWriter, r *http.Request) {
	bidID := strings.TrimPrefix(r.URL.Path, "/tx/bid/")
	org := r.URL.Query().Get("org")
	if org == "" {
		org = "org2"
	}
	c, err := s.contract(org, "ConfidentialFXContract")
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}
	res, err := c.EvaluateTransaction("ReadPrivateBid", bidID)
	if err != nil {
		writeJSON(w, http.StatusNotFound, map[string]string{"error": formatGatewayErr(err)})
		return
	}
	var bid any
	_ = json.Unmarshal(res, &bid)
	writeJSON(w, http.StatusOK, map[string]any{"org": org, "private_bid": bid})
}

func (s *Server) handleAcceptBid(w http.ResponseWriter, r *http.Request) {
	var req struct {
		GSTIN          string `json:"exporter_gstin"`
		ShippingBillNo string `json:"shipping_bill_no"`
		IRN            string `json:"invoice_irn"`
		BidID          string `json:"bid_id"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}
	c, _ := s.contract("org1", "AtomicSettlementContract")
	start := time.Now()
	res, err := c.SubmitTransaction("AcceptBidAndLockEscrow", req.GSTIN, req.ShippingBillNo, req.IRN, req.BidID)
	elapsed := time.Since(start).Milliseconds()
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]any{"latency_ms": elapsed, "error": formatGatewayErr(err)})
		return
	}
	var inv any
	_ = json.Unmarshal(res, &inv)
	writeJSON(w, http.StatusOK, map[string]any{"status": "FX_ESCROWED", "latency_ms": elapsed, "invoice": inv})
}

func (s *Server) handleSettleUPI(w http.ResponseWriter, r *http.Request) {
	var req struct {
		GSTIN            string `json:"exporter_gstin"`
		ShippingBillNo   string `json:"shipping_bill_no"`
		IRN              string `json:"invoice_irn"`
		UPITransactionID string `json:"upi_transaction_id"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}
	c, _ := s.contract("org1", "AtomicSettlementContract")
	start := time.Now()
	res, err := c.SubmitTransaction("ConfirmUPIDisbursement", req.GSTIN, req.ShippingBillNo, req.IRN, req.UPITransactionID)
	elapsed := time.Since(start).Milliseconds()
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]any{"latency_ms": elapsed, "error": formatGatewayErr(err)})
		return
	}
	var inv any
	_ = json.Unmarshal(res, &inv)
	writeJSON(w, http.StatusOK, map[string]any{"status": "INR_SETTLED_T0", "latency_ms": elapsed, "invoice": inv})
}

func (s *Server) handleSettleMaturity(w http.ResponseWriter, r *http.Request) {
	var req struct {
		GSTIN          string `json:"exporter_gstin"`
		ShippingBillNo string `json:"shipping_bill_no"`
		IRN            string `json:"invoice_irn"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}
	c, _ := s.contract("org2", "AtomicSettlementContract")
	start := time.Now()
	res, err := c.SubmitTransaction("SettleMaturity", req.GSTIN, req.ShippingBillNo, req.IRN)
	elapsed := time.Since(start).Milliseconds()
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]any{"latency_ms": elapsed, "error": formatGatewayErr(err)})
		return
	}
	var inv any
	_ = json.Unmarshal(res, &inv)
	writeJSON(w, http.StatusOK, map[string]any{"status": "MATURED_CLOSED", "latency_ms": elapsed, "invoice": inv})
}

// Fires two simultaneous mint transactions for the exact same invoice across Org1 & Org2
// to prove deterministic anti-double-pledging (MVCC_READ_CONFLICT / composite-key rejection).
func (s *Server) handleDoublePledgeAttack(w http.ResponseWriter, r *http.Request) {
	var req struct {
		GSTIN          string  `json:"exporter_gstin"`
		ShippingBillNo string  `json:"shipping_bill_no"`
		IRN            string  `json:"invoice_irn"`
		AmountUSD      float64 `json:"amount_usd"`
		MaturityDate   string  `json:"maturity_date"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}

	type attemptResult struct {
		Org       string `json:"org"`
		Status    string `json:"status"`
		LatencyMS int64  `json:"latency_ms"`
		Detail    string `json:"detail"`
	}

	results := make([]attemptResult, 2)
	var wg sync.WaitGroup
	startBarrier := make(chan struct{})

	targets := []string{"org1", "org2"}
	for i, orgName := range targets {
		wg.Add(1)
		go func(idx int, org string) {
			defer wg.Done()
			c, _ := s.contract(org, "InvoiceRWAContract")
			<-startBarrier // Fire both proposals at the exact same microsecond
			t0 := time.Now()
			_, err := c.SubmitTransaction(
				"MintExportInvoice",
				req.GSTIN,
				req.ShippingBillNo,
				req.IRN,
				fmt.Sprintf("%.2f", req.AmountUSD),
				req.MaturityDate,
			)
			ms := time.Since(t0).Milliseconds()
			if err != nil {
				results[idx] = attemptResult{Org: org, Status: "BLOCKED_BY_DRUNIX", LatencyMS: ms, Detail: formatGatewayErr(err)}
			} else {
				results[idx] = attemptResult{Org: org, Status: "COMMITTED", LatencyMS: ms, Detail: "First valid claim committed to ledger & YugabyteDB"}
			}
		}(i, orgName)
	}

	close(startBarrier)
	wg.Wait()

	committedCount := 0
	for _, r := range results {
		if r.Status == "COMMITTED" {
			committedCount++
		}
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"attack_prevented": committedCount <= 1,
		"committed_count":  committedCount,
		"attempts":         results,
	})
}

// Benchmarks concurrent read/simulation traffic distributed across Org1 & Org2 Stateless Lite Peers.
func (s *Server) handleBenchmarkBurst(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Requests int `json:"requests"`
	}
	_ = json.NewDecoder(r.Body).Decode(&req)
	if req.Requests <= 0 || req.Requests > 200 {
		req.Requests = 30
	}

	latencies := make([]float64, req.Requests)
	var errCount int64
	var mu sync.Mutex
	var wg sync.WaitGroup

	totalStart := time.Now()
	for i := 0; i < req.Requests; i++ {
		wg.Add(1)
		org := "org1"
		if i%2 == 1 {
			org = "org2"
		}
		go func(idx int, targetOrg string) {
			defer wg.Done()
			c, _ := s.contract(targetOrg, "InvoiceRWAContract")
			t0 := time.Now()
			_, err := c.EvaluateTransaction("GetAllInvoices")
			ms := float64(time.Since(t0).Microseconds()) / 1000.0
			mu.Lock()
			latencies[idx] = ms
			if err != nil {
				errCount++
			}
			mu.Unlock()
		}(i, org)
	}
	wg.Wait()
	totalSec := time.Since(totalStart).Seconds()

	sort.Float64s(latencies)
	p50 := latencies[int(math.Floor(0.50*float64(len(latencies)-1)))]
	p95 := latencies[int(math.Floor(0.95*float64(len(latencies)-1)))]

	writeJSON(w, http.StatusOK, map[string]any{
		"total_requests": req.Requests,
		"succeeded":      int64(req.Requests) - errCount,
		"failed":         errCount,
		"total_time_ms":  math.Round(totalSec * 1000),
		"throughput_rps": math.Round((float64(req.Requests)/totalSec)*10) / 10,
		"p50_ms":         math.Round(p50*10) / 10,
		"p95_ms":         math.Round(p95*10) / 10,
		"target_nodes":   []string{"lp1.org1 (7051)", "lp1.org2 (9051)"},
	})
}

func main() {
	cryptoRoot := envOr("DRUNIX_CRYPTO_ROOT", defaultCryptoRoot)
	channelName := envOr("DRUNIX_CHANNEL", defaultChannel)
	ccName := envOr("DRUNIX_CC", defaultChaincode)

	org1, err := connectOrg("org1", "Org1MSP", "org1.example.com", envOr("ORG1_ENDPOINT", "localhost:7051"), envOr("ORG1_GATEWAY_PEER", ""), cryptoRoot, channelName)
	if err != nil {
		log.Fatalf("Org1 Lite Peer connection failed: %v", err)
	}
	defer org1.Gateway.Close()
	defer org1.Conn.Close()

	org2, err := connectOrg("org2", "Org2MSP", "org2.example.com", envOr("ORG2_ENDPOINT", "localhost:9051"), envOr("ORG2_GATEWAY_PEER", ""), cryptoRoot, channelName)
	if err != nil {
		log.Fatalf("Org2 Lite Peer connection failed: %v", err)
	}
	defer org2.Gateway.Close()
	defer org2.Conn.Close()

	srv := &Server{
		orgs:        map[string]*OrgGateway{"org1": org1, "org2": org2},
		channelName: channelName,
		ccName:      ccName,
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/health", srv.handleHealth)
	mux.HandleFunc("/tx/mint", srv.handleMint)
	mux.HandleFunc("/tx/invoices", srv.handleGetAllInvoices)
	mux.HandleFunc("/tx/bid", srv.handleSubmitPrivateBid)
	mux.HandleFunc("/tx/bid/", srv.handleReadPrivateBid)
	mux.HandleFunc("/tx/accept-bid", srv.handleAcceptBid)
	mux.HandleFunc("/tx/settle-upi", srv.handleSettleUPI)
	mux.HandleFunc("/tx/settle-maturity", srv.handleSettleMaturity)
	mux.HandleFunc("/tx/attack-double-pledge", srv.handleDoublePledgeAttack)
	mux.HandleFunc("/tx/benchmark-burst", srv.handleBenchmarkBurst)

	port := envOr("GATEWAY_PORT", "8080")
	log.Printf("SettleX-MSME Drunix Gateway listening on :%s", port)
	log.Fatal(http.ListenAndServe(":"+port, mux))
}