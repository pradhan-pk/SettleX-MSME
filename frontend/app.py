import uuid
import pandas as pd
import requests
import streamlit as st

GW = "http://localhost:8080"
API = "http://localhost:8000"

st.set_page_config(page_title="SettleX-MSME | Citi x NPCI Drunix", layout="wide")
st.title("SettleX-MSME — Programmable RWA Export Factoring & Atomic FX Rail")
st.caption(
    "Powered by NPCI Drunix (Lite/Committing Peer Split • Stateless Validation Service • KeyDB Private Data • YugabyteDB SQL)"
)

# Keep demo IDs stable across Streamlit reruns (prevents Verify -> Mint ID drift)
if "demo_sb" not in st.session_state:
    st.session_state["demo_sb"] = f"SB2026{uuid.uuid4().hex[:4].upper()}"
if "demo_irn" not in st.session_state:
    st.session_state["demo_irn"] = f"IRN{uuid.uuid4().hex[:8].upper()}"
if "demo_bid_id" not in st.session_state:
    st.session_state["demo_bid_id"] = f"BID-CITI-{uuid.uuid4().hex[:4].upper()}"
if "atk_sb_val" not in st.session_state:
    st.session_state["atk_sb_val"] = f"SB-ATTACK-{uuid.uuid4().hex[:4].upper()}"
if "atk_irn_val" not in st.session_state:
    st.session_state["atk_irn_val"] = f"IRN-ATTACK-{uuid.uuid4().hex[:4].upper()}"


def fetch_invoices():
    try:
        r = requests.get(f"{GW}/tx/invoices", timeout=8)
        if r.ok:
            return r.json().get("invoices", [])
    except Exception:
        pass
    return []


tab1, tab2, tab3 = st.tabs([
    "1. MSME Exporter Portal (Org1MSP)",
    "2. Citi FX Treasury & YugabyteDB Risk Desk (Org2MSP)",
    "3. Drunix Telemetry & Chaos Lab",
])

# =====================================================================
# TAB 1: MSME EXPORTER PORTAL
# =====================================================================
with tab1:
    hdr_col, btn_col = st.columns([4, 1])
    hdr_col.subheader("Step A: Verify GSTN e-Invoice + ICEGATE Shipping Bill & Mint RWA Token")
    if btn_col.button("New Invoice IDs"):
        st.session_state["demo_sb"] = f"SB2026{uuid.uuid4().hex[:4].upper()}"
        st.session_state["demo_irn"] = f"IRN{uuid.uuid4().hex[:8].upper()}"
        st.rerun()

    col1, col2 = st.columns(2)
    with col1:
        gstin = st.text_input("Exporter GSTIN", value="27AAACR5055K1Z5")
        sb_no = st.text_input("ICEGATE Shipping Bill No.", key="demo_sb")
        irn = st.text_input("GSTN e-Invoice IRN", key="demo_irn")
    with col2:
        amount_usd = st.number_input("Invoice Value (USD)", min_value=1000.0, value=50000.0, step=5000.0)
        maturity = st.text_input("Maturity Date (YYYY-MM-DD)", value="2027-02-07")
        exporter_vpa = st.text_input("MSME UPI / e-Rupee Payout Handle", value="exports.bharat@okaxis")

    c_verify, c_mint = st.columns(2)
    if c_verify.button("1. Verify via GSTN & ICEGATE Oracle"):
        try:
            res = requests.post(
                f"{API}/mock/verify-trade-docs",
                json={
                    "exporter_gstin": gstin,
                    "shipping_bill_no": sb_no,
                    "invoice_irn": irn,
                    "amount_usd": amount_usd,
                },
                timeout=8,
            ).json()
            if res.get("verified"):
                st.success("Trade documents verified by GSTN / ICEGATE Oracle")
            else:
                st.warning("Trade document validation flagged an issue")
            st.json(res)
        except Exception as e:
            st.error(f"Oracle call failed: {e}")

    if c_mint.button("2. Mint RWA Export Token on Drunix", type="primary"):
        try:
            resp = requests.post(
                f"{GW}/tx/mint",
                json={
                    "org": "org1",
                    "exporter_gstin": gstin,
                    "shipping_bill_no": sb_no,
                    "invoice_irn": irn,
                    "amount_usd": amount_usd,
                    "maturity_date": maturity,
                },
                timeout=20,
            )
            data = resp.json()
            if resp.ok:
                st.success(f"Minted & committed via Org1 Lite Peer in {data.get('latency_ms')} ms")
                st.json(data)
            else:
                st.error(f"Rejected by Drunix ({data.get('latency_ms')} ms): {data.get('error')}")
        except Exception as e:
            st.error(f"Mint request failed: {e}")

    st.divider()
    st.subheader("Step B: Accept Confidential FX Bid & Trigger T+0 NPCI UPI Disbursement")
    invoices = fetch_invoices()
    if invoices:
        df = pd.DataFrame(invoices)
        display_cols = [
            c
            for c in [
                "invoice_key",
                "amount_usd",
                "status",
                "winning_bank_msp",
                "settled_amount_inr",
                "upi_transaction_id",
            ]
            if c in df.columns
        ]
        st.dataframe(df[display_cols], use_container_width=True)

        selected_key = st.selectbox("Select Tokenized Invoice", [i["invoice_key"] for i in invoices])
        sel = next(i for i in invoices if i["invoice_key"] == selected_key)

        b1, b2, b3 = st.columns(3)
        bid_id_accept = b1.text_input(
            "Winning Private Bid ID (from Citi Tab)",
            value=st.session_state.get("last_bid_id", st.session_state["demo_bid_id"]),
        )

        if b1.button("Accept Bid & Lock FX Escrow"):
            try:
                r = requests.post(
                    f"{GW}/tx/accept-bid",
                    json={
                        "exporter_gstin": sel["exporter_gstin"],
                        "shipping_bill_no": sel["shipping_bill_no"],
                        "invoice_irn": sel["invoice_irn"],
                        "bid_id": bid_id_accept,
                    },
                    timeout=20,
                )
                if r.ok:
                    st.success("FX Escrow locked on Drunix")
                else:
                    st.error(r.json().get("error", "Escrow lock failed"))
                st.json(r.json())
            except Exception as e:
                st.error(f"Accept bid failed: {e}")

        if b2.button("Disburse Instant INR (NPCI UPI T+0)"):
            try:
                payout = requests.post(
                    f"{API}/mock/npci-upi-payout",
                    json={
                        "exporter_gstin": sel["exporter_gstin"],
                        "exporter_vpa": exporter_vpa,
                        "amount_inr": sel.get("settled_amount_inr") or (sel["amount_usd"] * 84.0),
                    },
                    timeout=10,
                ).json()
                commit_resp = requests.post(
                    f"{GW}/tx/settle-upi",
                    json={
                        "exporter_gstin": sel["exporter_gstin"],
                        "shipping_bill_no": sel["shipping_bill_no"],
                        "invoice_irn": sel["invoice_irn"],
                        "upi_transaction_id": payout["upi_transaction_id"],
                    },
                    timeout=20,
                )
                commit = commit_resp.json()
                if commit_resp.ok:
                    st.success(f"T+0 Settlement Finalized | UTR: {payout['upi_transaction_id']}")
                else:
                    st.error(commit.get("error", "UPI finality commit failed"))
                st.json({"npci_payout": payout, "drunix_finality": commit})
            except Exception as e:
                st.error(f"UPI settlement failed: {e}")

        if b3.button("Close RWA on Day-60 Maturity"):
            try:
                r = requests.post(
                    f"{GW}/tx/settle-maturity",
                    json={
                        "exporter_gstin": sel["exporter_gstin"],
                        "shipping_bill_no": sel["shipping_bill_no"],
                        "invoice_irn": sel["invoice_irn"],
                    },
                    timeout=20,
                )
                if r.ok:
                    st.success("RWA obligation matured and closed on ledger")
                else:
                    st.error(r.json().get("error", "Maturity closure failed"))
                st.json(r.json())
            except Exception as e:
                st.error(f"Maturity settlement failed: {e}")
    else:
        st.info("No RWA export invoices minted yet. Mint one above or run seed_demo.py to populate the portfolio.")

# =====================================================================
# TAB 2: CITI FX TREASURY & YUGABYTEDB SQL RISK DESK
# =====================================================================
with tab2:
    t2_hdr, t2_btn = st.columns([4, 1])
    t2_hdr.subheader("Confidential FX & Factoring Bid (Routed via KeyDB Transient Private Data)")
    if t2_btn.button("New Bid ID"):
        st.session_state["demo_bid_id"] = f"BID-CITI-{uuid.uuid4().hex[:4].upper()}"
        st.rerun()

    invoices_t2 = fetch_invoices()
    if invoices_t2:
        inv_choice = st.selectbox(
            "Target Export Receivable",
            [i["invoice_key"] for i in invoices_t2],
            key="citi_inv_select",
        )
        inv_obj = next(i for i in invoices_t2 if i["invoice_key"] == inv_choice)

        try:
            quote = requests.get(
                f"{API}/mock/citi-fx-quote",
                params={"amount_usd": inv_obj["amount_usd"]},
                timeout=8,
            ).json()
            q1, q2, q3 = st.columns(3)
            q1.metric("Citi Wholesale FX Rate", f"₹{quote['citi_wholesale_rate']}/USD")
            q2.metric("Discount Spread", f"{quote['citi_discount_bps']} bps")
            q3.metric("MSME Savings vs Retail SWIFT", f"₹{quote['estimated_msme_savings_inr']:,.0f}")
            default_fx = float(quote["citi_wholesale_rate"])
            default_bps = int(quote["citi_discount_bps"])
        except Exception as e:
            st.warning(f"Citi FX quote feed unavailable: {e}")
            default_fx = 84.18
            default_bps = 45

        f1, f2, f3, f4 = st.columns(4)
        bid_id = f1.text_input("Bid ID", key="demo_bid_id")
        fx_rate = f2.number_input("Sealed FX Rate (INR/USD)", value=default_fx, step=0.05)
        disc_bps = f3.number_input("Discounting Spread (bps)", value=default_bps, step=5)
        buyer_name = f4.text_input("Confidential Overseas Buyer", value="EuroTech GmbH, Frankfurt")

        cb1, cb2 = st.columns(2)
        if cb1.button("Submit Sealed Bid to KeyDB Private Collection", type="primary"):
            try:
                r = requests.post(
                    f"{GW}/tx/bid",
                    json={
                        "org": "org2",
                        "exporter_gstin": inv_obj["exporter_gstin"],
                        "shipping_bill_no": inv_obj["shipping_bill_no"],
                        "invoice_irn": inv_obj["invoice_irn"],
                        "bid_id": bid_id,
                        "fx_rate_inr": fx_rate,
                        "discount_bps": disc_bps,
                        "buyer_name": buyer_name,
                    },
                    timeout=20,
                )
                res = r.json()
                if r.ok:
                    st.session_state["last_bid_id"] = bid_id
                    st.success(
                        f"Sealed FX bid stored in KeyDB Private Collection in {res.get('latency_ms')} ms (Only SHA-256 hash on public ledger)"
                    )
                else:
                    st.error(res.get("error", "Bid submission rejected"))
                st.json(res)
            except Exception as e:
                st.error(f"Bid submission failed: {e}")

        if cb2.button("Verify Private Bid Readback (Org2 Authorized Peer)"):
            try:
                target_bid = st.session_state.get("last_bid_id", bid_id)
                read_bid = requests.get(
                    f"{GW}/tx/bid/{target_bid}",
                    params={"org": "org2"},
                    timeout=10,
                ).json()
                st.json(read_bid)
            except Exception as e:
                st.error(f"Private bid readback failed: {e}")
    else:
        st.info("Mint an RWA invoice in Tab 1 first to submit a confidential Citi FX bid.")

    st.divider()
    st.subheader("Live YugabyteDB SQL Risk & Exposure Dashboard (Direct World-State SQL)")
    if st.button("Run Live SQL Risk Aggregation on YugabyteDB"):
        try:
            yb = requests.get(f"{API}/analytics/yugabyte-risk", timeout=10).json()
            if yb.get("ready"):
                m1, m2, m3 = st.columns(3)
                m1.metric("YugabyteDB Node", yb["yugabyte_node"])
                m2.metric("World-State Table", yb["state_table"])
                m3.metric("SQL Execution Time", f"{yb['query_latency_ms']} ms")

                st.markdown("**1. Real-Time Exposure by Exporter GSTIN (Live SQL `GROUP BY`)**")
                st.dataframe(pd.DataFrame(yb["exposure_by_gstin"]), use_container_width=True)

                st.markdown("**2. Portfolio Status Pipeline**")
                st.dataframe(pd.DataFrame(yb["status_pipeline"]), use_container_width=True)

                st.markdown("**3. Export Receivable Maturity Ladder**")
                st.dataframe(pd.DataFrame(yb["maturity_ladder"]), use_container_width=True)

                with st.expander("View Exact SQL Query Executed Directly on YugabyteDB"):
                    st.code(yb["executed_sql"], language="sql")
            else:
                st.warning(yb.get("message", "YugabyteDB state not ready yet."))
        except Exception as e:
            st.error(f"YugabyteDB SQL query failed: {e}")

# =====================================================================
# TAB 3: DRUNIX TELEMETRY & CHAOS LAB
# =====================================================================
with tab3:
    st.subheader("Live 5-Component Drunix Topology Health")
    h1, h2 = st.columns(2)
    with h1:
        st.markdown("**Lite Peer Gateways (`lp1.org1` & `lp1.org2`)**")
        try:
            st.json(requests.get(f"{GW}/health", timeout=5).json())
        except Exception as e:
            st.error(f"Gateway offline: {e}")
    with h2:
        st.markdown("**KeyDB Shared Transient Stores (`6479` & `6389`)**")
        try:
            st.json(requests.get(f"{API}/telemetry/keydb", timeout=5).json())
        except Exception as e:
            st.error(f"KeyDB telemetry offline: {e}")

    st.divider()
    st.subheader("Live Drunix Telemetry (Lite Peers • Committing Peers • Validation Service)")
    if st.button("Scrape Live Drunix Metrics & Validation Service Logs"):
        try:
            prom = requests.get(f"{API}/telemetry/prometheus", timeout=8).json()
            s = prom.get("summary", {})
            p1, p2, p3, p4, p5 = st.columns(5)
            p1.metric("LP1 Org1 Proposals", int(s.get("lp1_org1_endorsements", 0)))
            p2.metric("LP1 Org2 Proposals", int(s.get("lp1_org2_endorsements", 0)))
            p3.metric("CP1 Yugabyte SQL Calls", int(s.get("cp_org1_sql_writes", 0)))
            p4.metric("CP1 Block Height", int(s.get("cp_org1_block_height", 0)))
            p5.metric("Validation Services", f"{int(s.get('vs_online_count', 0))}/2 ONLINE")

            rows = []
            for name, info in prom.get("nodes", {}).items():
                t = info.get("totals", {})
                rows.append({
                    "Node": name,
                    "Role": info.get("role"),
                    "Status": "ONLINE" if info.get("reachable") else "OFFLINE",
                    "Endpoint": info.get("endpoint"),
                    "Endorser / gRPC": int(
                        t.get("endorser_proposals_received")
                        or t.get("grpc_server_unary_requests_completed")
                        or 0
                    ),
                    "YugabyteDB SQL Calls": int(t.get("DBcallSql_DBcall", 0)),
                    "Block Height": int(t.get("ledger_blockchain_height", 0)),
                })

            for name, info in prom.get("validation_services", {}).items():
                rows.append({
                    "Node": name,
                    "Role": info.get("role"),
                    "Status": "ONLINE" if info.get("reachable") else "OFFLINE",
                    "Endpoint": info.get("endpoint"),
                    "Endorser / gRPC": len(info.get("recent_logs", [])),
                    "YugabyteDB SQL Calls": 0,
                    "Block Height": 0,
                })

            st.dataframe(pd.DataFrame(rows), use_container_width=True)

            with st.expander("Live Stateless Validation Service Logs (vs1.org1 & vs1.org2)"):
                for vs_name, vs_info in prom.get("validation_services", {}).items():
                    st.markdown(
                        f"**{vs_name}** (`{vs_info.get('endpoint')}` — `{vs_info.get('container_status')}`)"
                    )
                    logs = vs_info.get("recent_logs", [])
                    st.code(
                        "\n".join(logs) if logs else "No recent log lines yet — submit a transaction.",
                        language="text",
                    )

            with st.expander("Live Drunix Custom YugabyteDB & Endorser Prometheus Samples (cp_org1 & lp1_org1)"):
                st.json({
                    "lp1_org1_samples": prom["nodes"].get("lp1_org1", {}).get("active_samples", [])[:20],
                    "cp_org1_samples": prom["nodes"].get("cp_org1", {}).get("active_samples", [])[:20],
                })
        except Exception as e:
            st.error(f"Telemetry scrape failed: {e}")

    st.divider()
    atk_hdr, atk_btn = st.columns([4, 1])
    atk_hdr.subheader("Demo Killer 1: Live Double-Pledging Attack (MVCC / Composite-Key Defense)")
    if atk_btn.button("New Attack Target"):
        st.session_state["atk_sb_val"] = f"SB-ATTACK-{uuid.uuid4().hex[:4].upper()}"
        st.session_state["atk_irn_val"] = f"IRN-ATTACK-{uuid.uuid4().hex[:4].upper()}"
        st.rerun()

    st.caption(
        "Fires two simultaneous Mint transactions for the EXACT same GSTIN + Shipping Bill + IRN across Org1 and Org2 at the same microsecond."
    )
    a1, a2, a3 = st.columns(3)
    atk_gstin = a1.text_input("Attack Target GSTIN", value="27AAACR5055K1Z5", key="atk_gstin")
    atk_sb = a2.text_input("Attack Shipping Bill", key="atk_sb_val")
    atk_irn = a3.text_input("Attack IRN", key="atk_irn_val")

    if st.button("Fire Simultaneous Double-Pledge Attack", type="primary"):
        try:
            res = requests.post(
                f"{GW}/tx/attack-double-pledge",
                json={
                    "exporter_gstin": atk_gstin,
                    "shipping_bill_no": atk_sb,
                    "invoice_irn": atk_irn,
                    "amount_usd": 75000.0,
                    "maturity_date": "2027-03-01",
                },
                timeout=25,
            ).json()
            if res.get("attack_prevented"):
                st.success(
                    f"Double-Financing Blocked! Only {res['committed_count']} transaction committed; duplicate deterministically rejected."
                )
            else:
                st.error("Unexpected duplicate commit!")
            st.json(res)
        except Exception as e:
            st.error(f"Double-pledge test failed: {e}")

    st.divider()
    st.subheader("Demo Killer 2: Stateless Lite Peer Concurrency Burst")
    burst_n = st.slider("Concurrent Requests Distributed Across lp1.org1 & lp1.org2", 10, 100, 40, step=10)
    if st.button("Run Lite Peer Concurrency Burst"):
        try:
            bench = requests.post(
                f"{GW}/tx/benchmark-burst",
                json={"requests": burst_n},
                timeout=30,
            ).json()
            b1, b2, b3, b4 = st.columns(4)
            b1.metric("Succeeded", f"{bench['succeeded']}/{bench['total_requests']}")
            b2.metric("Throughput", f"{bench['throughput_rps']} req/s")
            b3.metric("p50 Latency", f"{bench['p50_ms']} ms")
            b4.metric("p95 Latency", f"{bench['p95_ms']} ms")
            st.json(bench)
        except Exception as e:
            st.error(f"Benchmark burst failed: {e}")