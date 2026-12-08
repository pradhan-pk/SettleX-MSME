# Production Kubernetes Deployment Overlay (NPCI Falcon + Drunix)

Local hackathon demos run the full 11-container Drunix stack via Docker Compose.
For production deployment across bank and NPCI data centres, **SettleX-MSME** adapts **NPCI Falcon** (`github.com/npci/falcon`) Helm charts to orchestrate Drunix's 5-component runtime:

- **Stateless Horizontal Scaling (`HPA`):** `drunix-lp-org1` (Lite Peers) and `drunix-vs-org1` (Stateless Validation Service) scale independently on CPU load without replicating ledger PVCs.
- **Stateful Isolation (`StatefulSet`):** `drunix-cp-org1` (Committing Peer) remains pinned with dedicated IOPS storage for sequential MVCC checks and YugabyteDB SQL commits.
- **Zero-Gossip Private Data (`KeyDB`):** Org-local `keydb-org1` bridges transient private FX bids between Lite Peer pods and the Committing Peer pod.
- **Observability:** Native Prometheus scrape annotations align with Drunix operations ports (`9444`, `9454`, `9464`).

## Validate Manifests Locally
```bash
kubectl apply --dry-run=client -f falcon-k8s/org1-drunix-topology.yaml