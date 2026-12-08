# SettleX-MSME

**A Drunix-Powered Programmable RWA Export Factoring & Atomic Cross-Border FX Settlement Rail for Instant T+0 MSME Working Capital Liquidity**

Built for the **Citi × NPCI Drunix Hackathon 2026**, **SettleX-MSME** bridges **Citi's institutional cross-border FX & Trade Finance franchise** with **NPCI's instant domestic DPI payout rails (UPI / IMPS / Wholesale e-Rupee)** on top of **NPCI Drunix** (`github.com/npci/drunix`).

---

## Table of Contents

1. [Executive Summary & Impact](#1-executive-summary--impact)
2. [System Architecture & Drunix Mapping](#2-system-architecture--drunix-mapping)
3. [Repository Structure & Code Reference](#3-repository-structure--code-reference)
4. [Prerequisites & macOS Setup (Apple Silicon / Intel)](#4-prerequisites--macos-setup-apple-silicon--intel)
5. [Step-by-Step Installation & Deployment](#5-step-by-step-installation--deployment)
6. [Running the Application Stack](#6-running-the-application-stack)
7. [Seeding Demo Data & End-to-End Testing](#7-seeding-demo-data--end-to-end-testing)
8. [Live Telemetry, YugabyteDB SQL & KeyDB Verification](#8-live-telemetry-yugabytedb-sql--keydb-verification)
9. [Production Readiness with NPCI Falcon (Kubernetes)](#9-production-readiness-with-npci-falcon-kubernetes)
10. [Troubleshooting (Verified Fixes)](#10-troubleshooting-verified-fixes)
11. [Teardown & Clean Reset](#11-teardown--clean-reset)

---

## 1. Executive Summary & Impact

Indian MSMEs contribute **~45% of India's $441.8B merchandise exports (~$198.8B / ₹16.6 Lakh Crore TAM)** yet wait **30–90 days** for overseas buyer payment while losing **150–250 bps** to opaque retail FX board rates and SWIFT correspondent delays. Meanwhile, Tier-1 banks avoid small-ticket export factoring (`< $50,000`) due to manual underwriting costs and **double-financing fraud** (duplicate invoice pledging across disconnected lenders).

**SettleX-MSME solves this in four atomic stages on Drunix:**
1. **Verified RWA Tokenization:** Verifies GSTN e-Invoice (IRN) + Customs ICEGATE Shipping Bill hashes and mints a unique **RWA Export Receivable Token** keyed deterministically on `(GSTIN, ShippingBillNo, IRN)`.
2. **Confidential Multi-Bank FX Auction:** Institutional liquidity providers (Citi FX Treasury) submit sealed USD/INR wholesale rates, discounting spreads, and buyer PII strictly via **KeyDB Private Data Collections**—zero commercial leakage on the public ledger.
3. **Live SQL Risk & Anti-Fraud Checks:** Banks query **YugabyteDB** directly via SQL (`GROUP BY` exporter exposure, maturity ladders, pipeline status) without off-chain ETL indexers, while Drunix's **MVCC** layer deterministically blocks concurrent double-pledging attacks.
4. **Atomic T+0 Settlement:** Locks FX escrow on-chain and triggers instant INR disbursement via **NPCI UPI / Wholesale e-Rupee**, settling working capital in **T+0** instead of 60+ days.

**Quantified Impact (at 5% Capture / $10B Annual Volume):**
* **₹835 Crore ($100M)/yr** saved by MSMEs via 100 bps FX spread compression.
* **₹13,725 Crore ($1.64B)** in permanently trapped MSME balance-sheet liquidity unlocked.
* **₹300+ Crore ($36M+)/yr** saved by banks via ~70% automated underwriting cost reduction and elimination of duplicate-invoice fraud losses.

---

## 2. System Architecture & Drunix Mapping

```mermaid
flowchart TB
    UI["Streamlit 3-Persona Demo UI<br/>(localhost:8501)"]

    subgraph APP["Application & Integration Layer"]
        GW["Go Fabric v2.5 Gateway Bridge<br/>(localhost:8080)<br/>Org1MSP & Org2MSP gRPC Clients"]
        API["Python FastAPI Service<br/>(localhost:8000)<br/>YugabyteDB SQL • KeyDB/Prometheus • Mock DPI"]
    end

    subgraph DRUNIX["NPCI Drunix 11-Container Runtime (Channel: settlexchannel)"]
        subgraph ORG1["Org1MSP — Exporter Aggregator / Domestic Bank"]
            LP1["Lite Peer lp1.org1<br/>gRPC :7051 | Metrics :9444"]
            KDB1["KeyDB hlf_keydb_org1msp<br/>RESP :6479"]
            VS1["Stateless Validation vs1.org1<br/>gRPC :7071"]
            CP1["Committing Peer cp.org1<br/>gRPC :7061 | Metrics :9454"]
            YB1["YugabyteDB yugabyte-org1<br/>YSQL :5433"]
        end

        subgraph ORG2["Org2MSP — Citi FX Treasury"]
            LP2["Lite Peer lp1.org2<br/>gRPC :9051 | Metrics :9445"]
            KDB2["KeyDB hlf_keydb_org2msp<br/>RESP :6389"]
            VS2["Stateless Validation vs1.org2<br/>gRPC :9071"]
            CP2["Committing Peer cp.org2<br/>gRPC :9061 | Metrics :9455"]
            YB2["YugabyteDB yugabyte-org2<br/>YSQL :5123"]
        end

        ORD["Raft Orderer<br/>orderer.example.com :7050 | Metrics :9443"]
    end

    UI -->|REST Tx & Chaos Lab| GW
    UI -->|SQL Analytics, Mock DPI & Telemetry| API

    GW -->|Stateless Endorse + Transient Bids| LP1
    GW -->|Stateless Endorse + Transient Bids| LP2
    GW -->|Ordered Block Submission| ORD

    LP1 <-->|Transient Private Data| KDB1
    LP2 <-->|Transient Private Data| KDB2

    ORD -->|Ordered Blocks| CP1
    ORD -->|Ordered Blocks| CP2

    CP1 <-->|Parallel ECDSA / Policy Checks| VS1
    CP2 <-->|Parallel ECDSA / Policy Checks| VS2

    CP1 <-->|Batch Private State Sync| KDB1
    CP2 <-->|Batch Private State Sync| KDB2

    CP1 -->|MVCC + World-State Commit| YB1
    CP2 -->|MVCC + World-State Commit| YB2

    API -->|Direct YSQL Queries| YB1
    API -->|KeyDB INFO & Prometheus Scrape| KDB1
    API -->|Prometheus /metrics| LP1
    API -->|Prometheus /metrics| CP1
```

### Why Every Drunix Capability Is Essential

| Drunix Capability | Container(s) & Host Ports | Exact Role in SettleX-MSME |
| :--- | :--- | :--- |
| **Lite Peer / Committing Peer Split** | `lp1.org1` (`7051`), `lp1.org2` (`9051`) vs. `cp.org1` (`7061`), `cp.org2` (`9061`) | Stateless Lite Peers handle high-concurrency ERP simulation and endorsements without local ledger storage; Committing Peers isolate sequential MVCC checks and state writes. |
| **Stateless Validation Service** | `vs1.org1` (`7071`), `vs1.org2` (`9071`) | Decoupled pool offloading multi-org ECDSA signature and `AND('Org1MSP.peer','Org2MSP.peer')` endorsement policy checks from Committing Peers. |
| **YugabyteDB State Database (`-s yugabyte`)** | `yugabyte-org1` (`5433`), `yugabyte-org2` (`5123`) | Distributed ACID SQL world state replacing LevelDB/CouchDB. Enables sub-second SQL `GROUP BY` exporter risk exposure, pipeline metrics, and maturity ladders directly over live ledger state. |
| **KeyDB Shared Transient Store** | `hlf_keydb_org1msp` (`6479`), `hlf_keydb_org2msp` (`6389`) | Shared in-memory store between each org's Lite Peer and Committing Peer for Private Data Collection `collectionCitiExporterFX` (sealed FX spreads & buyer PII), cutting peer-to-peer gossip latency. |
| **Golang Chaincode (`settlex-cc`)** | `dev-peer0.org1...`, `dev-peer0.org2...` | Multi-contract Go smart contract (`fabric-contract-api-go/v2`) enforcing deterministic composite keys, transient-only private FX bids, and HTLC settlement transitions. |
| **Raft Orderer** | `orderer.example.com` (`7050`, `7053`, `9443`) | Orders endorsed multi-org transactions into immutable blocks delivered to Committing Peers. |
| **NPCI Falcon K8s Overlays** | `falcon-k8s/` | Production Kubernetes manifests and Helm overlays with independent `HorizontalPodAutoscaler` rules for stateless Lite Peers and Validation Services. |

---

## 3. Repository Structure & Code Reference

```text
SettleX-MSME/
├── drunix/                         # Cloned [github.com/npci/drunix](https://github.com/npci/drunix) (test-network runtime & binaries)
├── collections_config.json         # KeyDB Private Data Collection policy (collectionCitiExporterFX)
├── chaincode/                      # Golang smart contracts deployed as settlex-cc
│   ├── main.go                     # Registers all 3 contracts via contractapi.NewChaincode
│   ├── contracts/settlex.go        # InvoiceRWAContract, ConfidentialFXContract, AtomicSettlementContract
│   ├── go.mod / go.sum             # Go module definition
│   └── vendor/                     # Vendored deps for deterministic Docker chaincode builds
├── gateway-api/                    # Go Fabric v2.5 Gateway SDK -> REST bridge (port 8080)
│   ├── main.go                     # Dual-org gRPC clients (Org1 & Org2 Lite Peers) + chaos/burst tests
│   └── go.mod / go.sum
├── analytics-mock-api/             # Python FastAPI service (port 8000)
│   └── main.py                     # YugabyteDB auto-discovery SQL, Prometheus/KeyDB telemetry, mock DPI rails
├── frontend/                       # Streamlit 3-persona live demo UI (port 8501)
│   └── app.py                      # Tab 1: MSME Portal | Tab 2: Citi FX & SQL Risk | Tab 3: Telemetry & Chaos Lab
├── falcon-k8s/                     # Production NPCI Falcon Kubernetes manifests & Helm overlay
│   ├── falcon-values-override.yaml # Multi-org sizing (4:1 LP:CP for Exporter Org, 0 LP for Observer)
│   ├── org1-drunix-topology.yaml   # Deployments, StatefulSet, Services, and HPAs for Org1
│   └── README.md
├── seed_demo.py                    # Populates 5 MSME export receivables across 3 GSTINs & 4 lifecycle stages
└── README.md
```

### Smart Contracts (`chaincode/contracts/settlex.go`)

All chaincode writes use deterministic transaction timestamps (`GetTxTimestamp()`) to guarantee identical read/write sets across Org1 and Org2 Lite Peers.

| Contract Namespace | Method | Behavior |
| :--- | :--- | :--- |
| `InvoiceRWAContract` | `MintExportInvoice(gstin, sbNo, irn, amountUSD, maturityDate)` | Creates composite key `INV\0gstin\0sbNo\0irn`. Rejects duplicates with `DOUBLE_PLEDGE_DETECTED` (and `MVCC_READ_CONFLICT` under simultaneous race). Writes flat typed JSON to YugabyteDB world state. |
| `InvoiceRWAContract` | `GetInvoice` / `GetAllInvoices` | Reads single or all tokenized receivables via partial composite key scan. |
| `ConfidentialFXContract` | `SubmitPrivateBid(gstin, sbNo, irn)` | Reads `bid` JSON strictly from `GetTransient()` (rejects public args). Writes private quote (`fx_rate_inr`, `discount_bps`, `buyer_name`) via `PutPrivateData("collectionCitiExporterFX", ...)` through KeyDB. Returns SHA-256 hash. |
| `ConfidentialFXContract` | `ReadPrivateBid(bidID)` | Reads sealed FX bid from private state (authorized collection members only). |
| `AtomicSettlementContract` | `AcceptBidAndLockEscrow(gstin, sbNo, irn, bidID)` | Reads winning private bid, computes net INR payout (`amountUSD * fxRate * (1 - discountBps/10000)`), stores winning bid SHA-256 hash on public state, and transitions status to `FX_ESCROWED`. |
| `AtomicSettlementContract` | `ConfirmUPIDisbursement(gstin, sbNo, irn, upiTxID)` | Records NPCI UPI/e-Rupee UTR and transitions status to `INR_SETTLED_T0`. |
| `AtomicSettlementContract` | `SettleMaturity(gstin, sbNo, irn)` | Closes and retires the RWA obligation (`MATURED_CLOSED`) when the overseas buyer settles Citi Nostro. |

### REST API Endpoints

**Go Fabric Gateway Bridge (`http://localhost:8080`)**
* `GET  /health` — Live Org1/Org2 Lite Peer endpoints, MSP IDs, and TLS SNI metadata.
* `POST /tx/mint` — Submits `MintExportInvoice` via Org1 Lite Peer.
* `GET  /tx/invoices` — Evaluates `GetAllInvoices`.
* `POST /tx/bid` — Submits `SubmitPrivateBid` with transient payload via Org2 Lite Peer (KeyDB PDC).
* `GET  /tx/bid/{bid_id}?org=org2` — Reads private FX bid back from authorized org peer.
* `POST /tx/accept-bid` — Executes `AcceptBidAndLockEscrow`.
* `POST /tx/settle-upi` — Executes `ConfirmUPIDisbursement`.
* `POST /tx/settle-maturity` — Executes `SettleMaturity`.
* `POST /tx/attack-double-pledge` — Fires two goroutines synchronized on a channel barrier to submit the exact same invoice across Org1 and Org2 simultaneously, proving deterministic anti-double-pledge rejection.
* `POST /tx/benchmark-burst` — Fires `N` (10–200) concurrent requests distributed round-robin across `lp1.org1` and `lp1.org2`, reporting throughput (`req/s`), `p50`, and `p95` latency.

**Python FastAPI Analytics & Mock Rails (`http://localhost:8000`)**
* `GET  /analytics/schema?refresh=true` — Auto-discovers Drunix's YugabyteDB world-state table (`yugabyte.settlexchannel.settlex-cc`) and value column (explicitly excluding `db_metadata`).
* `GET  /analytics/yugabyte-risk` — Executes live YSQL `GROUP BY` aggregations directly on `yugabyte-org1` (`exposure_by_gstin`, `status_pipeline`, `maturity_ladder`) + returns raw SQL and execution time in ms.
* `GET  /telemetry/keydb` — Queries `INFO` over raw Redis RESP TCP on both `6479` (Org1) and `6389` (Org2).
* `GET  /telemetry/prometheus` — Scrapes live Prometheus `/metrics` from `lp1.org1` (`9444`), `lp1.org2` (`9445`), `cp.org1` (`9454`), `cp.org2` (`9455`), and `orderer` (`9443`)—including Drunix's custom `DBcallSql_DBcall` and `SQL_SQLDBCallTime` metrics—plus live container status and recent logs from `vs1.org1` and `vs1.org2`.
* `POST /mock/verify-trade-docs` — Deterministic GSTN e-Invoice IRN + Customs ICEGATE LEO verification oracle.
* `GET  /mock/citi-fx-quote?amount_usd=50000` — Simulated Citi wholesale USD/INR rate feed vs. retail SWIFT board rate savings calculator.
* `POST /mock/npci-upi-payout` — Simulated NPCI UPI / Wholesale e-Rupee T+0 payout rail returning UTR receipt.

---

## 4. Prerequisites & macOS Setup (Apple Silicon / Intel)

### 1. Configure Docker Desktop (Mandatory on macOS)
Open **Docker Desktop → Settings**:
* **Resources:**
  * **Memory:** Minimum **8 GB** (10–12 GB recommended for 11 Drunix containers + YugabyteDB).
  * **CPUs:** Minimum **4 cores**.
  * **Disk image:** At least **40 GB** free.
* **General (Critical for Apple Silicon & Fabric v2.5 Chaincode Builds):**
  * **Enable** *Use Rosetta for x86_64/amd64 emulation on Apple Silicon* (under Apple Virtualization framework).
  * **UNCHECK** *Use containerd for pulling and storing images* and click **Apply & restart**.
    * *Why:* Docker Engine 28.x with `io.containerd.snapshotter.v1` breaks Hyperledger Fabric v2.5's legacy `/build` API (`go-dockerclient`), causing `dev-peer` chaincode images to vanish after `InstallChaincode`. Switching to classic `overlay2` resolves this cleanly.

Verify classic `overlay2` is active:
```bash
docker info 2>/dev/null | grep -iE "Server Version|Storage Driver|driver-type"
# Expected: Storage Driver: overlay2 (NO containerd.snapshotter line)
```

### 2. Install Go, `jq`, and Git (Homebrew)
```bash
which brew || /bin/bash -c "$(curl -fsSL [https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh](https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh))"
brew install go jq git
echo 'export PATH=$PATH:$(go env GOPATH)/bin' >> ~/.zshrc
source ~/.zshrc
```

### 3. Create Isolated Python Conda Environment
```bash
conda create -n settlex python=3.11 -y
conda activate settlex
pip install fastapi uvicorn psycopg2-binary httpx pydantic streamlit pandas requests
```

---

## 5. Step-by-Step Installation & Deployment

### Step 1: Clone NPCI Drunix & Prepare Binaries
```bash
cd /Users/pradhan/Documents/Codes/SettleX-MSME
git clone [https://github.com/npci/drunix.git](https://github.com/npci/drunix.git)
cd drunix/drunix-network/test-network
```
Follow the binary generation step in `drunix/drunix-network/test-network/README.md` so `../bin` contains `peer`, `orderer`, `configtxgen`, `configtxlator`, and `cryptogen`.

### Step 2: Pull & Tag Drunix Chaincode Builder Images
`network.sh` does not automatically pull `npcioss/drunix-ccenv:1.0` or `npcioss/drunix-baseos:1.0`. Pull the compatible Hyperledger Fabric 2.5 `linux/amd64` images and tag them:
```bash
docker pull --platform linux/amd64 hyperledger/fabric-ccenv:2.5
docker tag hyperledger/fabric-ccenv:2.5 npcioss/drunix-ccenv:1.0

docker pull --platform linux/amd64 hyperledger/fabric-baseos:2.5
docker tag hyperledger/fabric-baseos:2.5 npcioss/drunix-baseos:1.0
```

### Step 3: Start the 11-Container Drunix Network with YugabyteDB
We use `cryptogen` (omitting `-ca` to avoid unnecessary CA containers and `fabric-ca-client` dependency):
```bash
cd /Users/pradhan/Documents/Codes/SettleX-MSME/drunix/drunix-network/test-network
export DOCKER_DEFAULT_PLATFORM=linux/amd64

./network.sh up createChannel -c settlexchannel -s yugabyte
```

Confirm all 11 containers are healthy:
```bash
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
```
Expected containers: `lp1.org1`, `lp1.org2`, `cp.org1`, `cp.org2`, `vs1.org1`, `vs1.org2`, `orderer.example.com`, `yugabyte-org1`, `yugabyte-org2`, `hlf_keydb_org1msp`, `hlf_keydb_org2msp`.

### Step 4: Vendor & Deploy `settlex-cc` Chaincode
```bash
cd /Users/pradhan/Documents/Codes/SettleX-MSME/chaincode
go mod tidy
go mod vendor
go build ./...
```

Deploy onto `settlexchannel` with KeyDB Private Data Collection (`collections_config.json`) and strict cross-org endorsement policy (`AND('Org1MSP.peer','Org2MSP.peer')`):
```bash
cd /Users/pradhan/Documents/Codes/SettleX-MSME/drunix/drunix-network/test-network
export DOCKER_DEFAULT_PLATFORM=linux/amd64

./network.sh deployCC \
  -c settlexchannel \
  -ccn settlex-cc \
  -ccp /Users/pradhan/Documents/Codes/SettleX-MSME/chaincode \
  -ccl go \
  -cccg /Users/pradhan/Documents/Codes/SettleX-MSME/collections_config.json \
  -ccep "AND('Org1MSP.peer','Org2MSP.peer')"
```

Confirm both compiled `dev-peer` chaincode images exist:
```bash
docker images | grep dev-peer
```

---

## 6. Running the Application Stack

Open **three separate terminal tabs** and launch the three services in order:

### Terminal 1 — Go Fabric Gateway Bridge (Port `8080`)
```bash
cd /Users/pradhan/Documents/Codes/SettleX-MSME/gateway-api
go mod tidy
go run main.go
```
*Confirm startup logs show:*
```text
[OK] Connected org1 (Org1MSP) -> Lite Peer localhost:7051 ...
[OK] Connected org2 (Org2MSP) -> Lite Peer localhost:9051 ...
SettleX-MSME Drunix Gateway listening on :8080
```

### Terminal 2 — Python FastAPI Analytics & Mock DPI Service (Port `8000`)
```bash
conda activate settlex
cd /Users/pradhan/Documents/Codes/SettleX-MSME/analytics-mock-api
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

### Terminal 3 — Streamlit 3-Persona Demo UI (Port `8501`)
```bash
conda activate settlex
cd /Users/pradhan/Documents/Codes/SettleX-MSME/frontend
streamlit run app.py
```

Open **`http://localhost:8501`** in your browser.

---

## 7. Seeding Demo Data & End-to-End Testing

### 1. Seed a Multi-Exporter Portfolio (Optional, Recommended Before Demo)
Pre-populates 5 realistic Indian MSME export receivables across 3 GSTINs (Pune Auto Components, Surat Textiles, Tiruppur Knitwear) covering all lifecycle stages (`MATURED_CLOSED`, `INR_SETTLED_T0`, `FX_ESCROWED`, and a fresh `MINTED` invoice ready for live bidding):

```bash
conda activate settlex
cd /Users/pradhan/Documents/Codes/SettleX-MSME
python seed_demo.py
```
*(To seed an additional batch on the same channel without colliding with existing keys, pass a suffix: `python seed_demo.py --suffix R2`.)*

### 2. Automated CLI Smoke Test Suite (`curl`)

```bash
# 1. Gateway Health (Org1 & Org2 Lite Peers)
curl -s http://localhost:8080/health | jq

# 2. Mint an RWA Export Invoice via Org1 Lite Peer
curl -s -X POST http://localhost:8080/tx/mint \
  -H "Content-Type: application/json" \
  -d '{
    "org": "org1",
    "exporter_gstin": "27AAACR5055K1Z5",
    "shipping_bill_no": "SB2026SMOKE01",
    "invoice_irn": "IRN2026SMOKE01",
    "amount_usd": 50000,
    "maturity_date": "2027-02-28"
  }' | jq

# 3. Submit a Confidential FX Bid via Org2 Lite Peer -> KeyDB Private Data Collection
curl -s -X POST http://localhost:8080/tx/bid \
  -H "Content-Type: application/json" \
  -d '{
    "org": "org2",
    "exporter_gstin": "27AAACR5055K1Z5",
    "shipping_bill_no": "SB2026SMOKE01",
    "invoice_irn": "IRN2026SMOKE01",
    "bid_id": "BID-SMOKE-01",
    "fx_rate_inr": 84.18,
    "discount_bps": 45,
    "buyer_name": "EuroTech GmbH, Frankfurt"
  }' | jq

# 4. Verify Private Bid Readback (Authorized Org2 Peer)
curl -s "http://localhost:8080/tx/bid/BID-SMOKE-01?org=org2" | jq

# 5. Accept Bid & Lock FX Escrow -> Confirm T+0 UPI Settlement
curl -s -X POST http://localhost:8080/tx/accept-bid \
  -H "Content-Type: application/json" \
  -d '{"exporter_gstin":"27AAACR5055K1Z5","shipping_bill_no":"SB2026SMOKE01","invoice_irn":"IRN2026SMOKE01","bid_id":"BID-SMOKE-01"}' | jq

curl -s -X POST http://localhost:8080/tx/settle-upi \
  -H "Content-Type: application/json" \
  -d '{"exporter_gstin":"27AAACR5055K1Z5","shipping_bill_no":"SB2026SMOKE01","invoice_irn":"IRN2026SMOKE01","upi_transaction_id":"NPCIUPI2026SMOKE99"}' | jq

# 6. Fire Simultaneous Double-Pledge Attack (Expect attack_prevented: true, committed_count: 1)
curl -s -X POST http://localhost:8080/tx/attack-double-pledge \
  -H "Content-Type: application/json" \
  -d '{"exporter_gstin":"27AAACR5055K1Z5","shipping_bill_no":"SB-RACE-01","invoice_irn":"IRN-RACE-01","amount_usd":75000,"maturity_date":"2027-03-01"}' | jq

# 7. Run 40-Request Concurrent Lite Peer Burst Benchmark
curl -s -X POST http://localhost:8080/tx/benchmark-burst \
  -H "Content-Type: application/json" \
  -d '{"requests": 40}' | jq
```

### 3. UI Verification Checklist (`http://localhost:8501`)
* **Tab 1 (MSME Exporter):** Verify GSTN/ICEGATE oracle → Mint RWA Token → Accept Citi bid → Disburse instant INR via NPCI UPI T+0 → Close on Day-60 Maturity.
* **Tab 2 (Citi FX & Risk Desk):** Submit sealed bid to KeyDB → Verify private readback → Run **Live SQL Risk Aggregation on YugabyteDB** and inspect the executed SQL query.
* **Tab 3 (Telemetry & Chaos Lab):** Scrape live Drunix Prometheus metrics + Validation Service logs → Fire Simultaneous Double-Pledge Attack → Run Stateless Lite Peer Concurrency Burst.

---

## 8. Live Telemetry, YugabyteDB SQL & KeyDB Verification

Direct CLI commands to inspect Drunix's underlying engines during technical Q&A:

```bash
# Inspect YugabyteDB world-state table schema (note: bind host is yugabyte-org1, not localhost)
docker exec -it yugabyte-org1 ysqlsh -h yugabyte-org1 -U yugabyte -d yugabyte -c '\d "settlexchannel"."settlex-cc"'

# Verify FastAPI auto-discovered YugabyteDB schema & live SQL analytics
curl -s "http://localhost:8000/analytics/schema?refresh=true" | jq
curl -s http://localhost:8000/analytics/yugabyte-risk | jq '{node: .yugabyte_node, table: .state_table, ms: .query_latency_ms, exposure: .exposure_by_gstin}'

# Ping Org1 & Org2 KeyDB instances
docker exec -it hlf_keydb_org1msp keydb-cli ping
docker exec -it hlf_keydb_org2msp keydb-cli ping
curl -s http://localhost:8000/telemetry/keydb | jq

# Scrape live Prometheus summary (LP1 proposals, CP1 YugabyteDB SQL writes, Block Height, VS1 online status)
curl -s http://localhost:8000/telemetry/prometheus | jq '.summary'

# Inspect raw Drunix YugabyteDB write metrics on Committing Peer vs. read metrics on Lite Peer
curl -s http://localhost:9454/metrics | grep -E "^DBcallSql_DBcall|^ledger_blockchain_height"
curl -s http://localhost:9444/metrics | grep -E "^DBcallSql_DBcall|^endorser_"
```

---

## 9. Production Readiness with NPCI Falcon (Kubernetes)

The `falcon-k8s/` directory adapts **NPCI Falcon** (`github.com/npci/falcon`) Helm templates to deploy Drunix's 5-component runtime on enterprise Kubernetes clusters:
* **Asymmetric Scaling (`falcon-values-override.yaml`):** Deploys a **4:1 Lite-to-Committing Peer ratio** (autoscale 2–12 pods) for `ExporterAggregatorMSP` to absorb API bursts, and **0 Lite Peers** for `NPCIRegulatoryObserverMSP` (read-only audit node).
* **Independent HPAs (`org1-drunix-topology.yaml`):** Horizontally autoscales stateless `drunix-lp-org1` and `drunix-vs-org1` on CPU utilization while pinning `drunix-cp-org1` as a dedicated `StatefulSet` with IOPS storage.

Validate manifests locally:
```bash
kubectl apply --dry-run=client -f falcon-k8s/org1-drunix-topology.yaml
```

---

## 10. Troubleshooting (Verified Fixes)

| Symptom / Error | Root Cause | Verified Fix |
| :--- | :--- | :--- |
| `fabric-ca-client binary not found` on `./network.sh up ... -ca` | `npci/drunix` builds core Drunix binaries but does not bundle `fabric-ca-client`. | Omit `-ca` to use `cryptogen`: `./network.sh up createChannel -c settlexchannel -s yugabyte`. |
| `No such image: npcioss/drunix-ccenv:1.0` during `deployCC` | Drunix looks for branded Fabric 2.5 builder/runtime tags locally. | Pull `hyperledger/fabric-ccenv:2.5` and `fabric-baseos:2.5` (`--platform linux/amd64`) and tag them as `npcioss/drunix-ccenv:1.0` and `npcioss/drunix-baseos:1.0`. |
| `deployCC` commits successfully, but Mint fails with `No such image: dev-peer0.org1...` | Docker Desktop's `io.containerd.snapshotter.v1` image store breaks Fabric v2.5's legacy `/build` tag registration. | Uncheck **Use containerd for pulling and storing images** in Docker Desktop → Settings → General, restart Docker, re-tag `ccenv`/`baseos`, bring network up, re-deploy `settlex-cc`, and restart `gateway-api`. |
| `'CORE_CHAINCODE_ID_NAME' must be set` when running `go run main.go` | Executed `main.go` inside `chaincode/` instead of `gateway-api/`. | Run `go run main.go` from `gateway-api/` only; Drunix peers launch `chaincode/` automatically inside Docker. |
| `ysqlsh` fails with `connection to server at localhost:5433 failed` inside container | `yugabyted` binds inside Docker to the container hostname (`yugabyte-org1`). | Pass `-h yugabyte-org1`: `docker exec -it yugabyte-org1 ysqlsh -h yugabyte-org1 -U yugabyte`. |
| YugabyteDB SQL dashboard returns empty tables even after Mint succeeds | Auto-discovery matched `db_metadata` instead of the state value column. | Ensure `analytics-mock-api/main.py` excludes columns containing `"meta"` and hit `GET /analytics/schema?refresh=true`. |
| `curl http://localhost:9464/metrics` returns `Connection reset by peer` | Default Drunix compose leaves `CORE_OPERATIONS_LISTENADDRESS` unset on `vs1.org1`/`vs1.org2`. | Expected behavior—`/telemetry/prometheus` automatically reads live Prometheus metrics from `9443/9444/9445/9454/9455` and live container logs/status from `vs1.org1` and `vs1.org2`. |
| Gateway gRPC TLS certificate mismatch after `./network.sh down` | `network.sh down` regenerates `organizations/` TLS and MSP certs. | Restart `gateway-api` (`Ctrl+C`, then `go run main.go`) and restart `uvicorn` after every network recreate. |

---

## 11. Teardown & Clean Reset

To stop all Drunix containers, wipe volumes, and start from a clean slate:

```bash
# 1. Stop Streamlit, FastAPI, and Go Gateway (Ctrl+C in their respective terminal tabs)

# 2. Bring down the Drunix network and clear ledger/YugabyteDB/KeyDB volumes
cd /Users/pradhan/Documents/Codes/SettleX-MSME/drunix/drunix-network/test-network
export DOCKER_DEFAULT_PLATFORM=linux/amd64
./network.sh down
```