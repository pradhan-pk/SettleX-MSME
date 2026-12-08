"""
Seeds realistic Indian MSME export receivables onto the live Drunix network
so Citi's YugabyteDB SQL Risk Desk shows a rich multi-exporter portfolio during the demo.
"""

import argparse
import sys
import requests

GW = "http://localhost:8080"
API = "http://localhost:8000"

SEED_PORTFOLIO = [
    {
        "label": "Pune Auto Components (Closed Maturity)",
        "exporter_gstin": "27AAACP1234F1Z5",
        "shipping_bill_no": "SB2026PNQ01",
        "invoice_irn": "IRN2026PNQ0001",
        "amount_usd": 82500.0,
        "maturity_date": "2027-01-15",
        "buyer_name": "Bavaria DriveTech GmbH, Munich",
        "fx_rate_inr": 84.22,
        "discount_bps": 40,
        "target_stage": "MATURED_CLOSED",
    },
    {
        "label": "Pune Auto Components (Active T+0 Settled)",
        "exporter_gstin": "27AAACP1234F1Z5",
        "shipping_bill_no": "SB2026PNQ02",
        "invoice_irn": "IRN2026PNQ0002",
        "amount_usd": 41200.0,
        "maturity_date": "2027-02-20",
        "buyer_name": "Nordic Mobility AB, Gothenburg",
        "fx_rate_inr": 84.18,
        "discount_bps": 45,
        "target_stage": "INR_SETTLED_T0",
    },
    {
        "label": "Surat Textiles (Active T+0 Settled)",
        "exporter_gstin": "24AABCS9876K1Z2",
        "shipping_bill_no": "SB2026STV01",
        "invoice_irn": "IRN2026STV0001",
        "amount_usd": 64000.0,
        "maturity_date": "2027-02-10",
        "buyer_name": "Thames Apparel Group Ltd, London",
        "fx_rate_inr": 84.15,
        "discount_bps": 50,
        "target_stage": "INR_SETTLED_T0",
    },
    {
        "label": "Tiruppur Knitwear (FX Escrowed - Ready for UPI T+0)",
        "exporter_gstin": "33AAACT4567M1Z9",
        "shipping_bill_no": "SB2026TUP01",
        "invoice_irn": "IRN2026TUP0001",
        "amount_usd": 55000.0,
        "maturity_date": "2027-03-05",
        "buyer_name": "Pacific Retail Corp, Los Angeles",
        "fx_rate_inr": 84.20,
        "discount_bps": 42,
        "target_stage": "FX_ESCROWED",
    },
    {
        "label": "Surat Textiles (Freshly Minted - Ready for Live Citi Bid)",
        "exporter_gstin": "24AABCS9876K1Z2",
        "shipping_bill_no": "SB2026STV02",
        "invoice_irn": "IRN2026STV0002",
        "amount_usd": 38500.0,
        "maturity_date": "2027-03-18",
        "buyer_name": "Atelier Mode SAS, Paris",
        "fx_rate_inr": 84.19,
        "discount_bps": 45,
        "target_stage": "MINTED",
    },
]


def post(url: str, payload: dict) -> tuple[bool, dict]:
    r = requests.post(url, json=payload, timeout=20)
    try:
        data = r.json()
    except Exception:
        data = {"raw": r.text}
    return r.ok, data


def main():
    parser = argparse.ArgumentParser(description="Seed SettleX-MSME demo portfolio onto Drunix")
    parser.add_argument("--suffix", default="", help="Optional suffix (e.g. R2) if re-seeding on the same channel")
    args = parser.parse_args()

    # Preflight health check
    try:
        assert requests.get(f"{GW}/health", timeout=5).ok
        assert requests.get(f"{API}/telemetry/keydb", timeout=5).ok
    except Exception as exc:
        print(f"[ERROR] Gateway ({GW}) or FastAPI ({API}) not reachable: {exc}")
        sys.exit(1)

    for idx, item in enumerate(SEED_PORTFOLIO, start=1):
        sb = f"{item['shipping_bill_no']}{args.suffix}"
        irn = f"{item['invoice_irn']}{args.suffix}"
        bid_id = f"BID-SEED-{idx:02d}{args.suffix}"
        stage = item["target_stage"]

        print(f"\n[{idx}/{len(SEED_PORTFOLIO)}] {item['label']} -> target: {stage}")

        ok, res = post(
            f"{GW}/tx/mint",
            {
                "org": "org1",
                "exporter_gstin": item["exporter_gstin"],
                "shipping_bill_no": sb,
                "invoice_irn": irn,
                "amount_usd": item["amount_usd"],
                "maturity_date": item["maturity_date"],
            },
        )
        if not ok:
            print(f"  - Mint skipped/rejected: {res.get('error', res)}")
            continue
        print(f"  - Minted RWA ({res.get('latency_ms')} ms)")

        if stage == "MINTED":
            continue

        ok, bid_res = post(
            f"{GW}/tx/bid",
            {
                "org": "org2",
                "exporter_gstin": item["exporter_gstin"],
                "shipping_bill_no": sb,
                "invoice_irn": irn,
                "bid_id": bid_id,
                "fx_rate_inr": item["fx_rate_inr"],
                "discount_bps": item["discount_bps"],
                "buyer_name": item["buyer_name"],
            },
        )
        if not ok:
            print(f"  - Private Bid failed: {bid_res}")
            continue
        print(f"  - KeyDB Private Bid {bid_id} committed ({bid_res.get('latency_ms')} ms)")

        ok, esc_res = post(
            f"{GW}/tx/accept-bid",
            {
                "exporter_gstin": item["exporter_gstin"],
                "shipping_bill_no": sb,
                "invoice_irn": irn,
                "bid_id": bid_id,
            },
        )
        if not ok:
            print(f"  - Escrow lock failed: {esc_res}")
            continue
        settled_inr = esc_res.get("invoice", {}).get("settled_amount_inr", item["amount_usd"] * item["fx_rate_inr"])
        print(f"  - FX Escrowed (Net INR: {settled_inr:,.2f})")

        if stage == "FX_ESCROWED":
            continue

        _, payout = post(
            f"{API}/mock/npci-upi-payout",
            {
                "exporter_gstin": item["exporter_gstin"],
                "exporter_vpa": f"exporter{idx}@okaxis",
                "amount_inr": settled_inr,
            },
        )
        ok, upi_res = post(
            f"{GW}/tx/settle-upi",
            {
                "exporter_gstin": item["exporter_gstin"],
                "shipping_bill_no": sb,
                "invoice_irn": irn,
                "upi_transaction_id": payout["upi_transaction_id"],
            },
        )
        if not ok:
            print(f"  - UPI settlement failed: {upi_res}")
            continue
        print(f"  - T+0 UPI Settled ({payout['upi_transaction_id']})")

        if stage == "MATURED_CLOSED":
            ok, mat_res = post(
                f"{GW}/tx/settle-maturity",
                {
                    "exporter_gstin": item["exporter_gstin"],
                    "shipping_bill_no": sb,
                    "invoice_irn": irn,
                },
            )
            print(f"  - Maturity Closed ({mat_res.get('latency_ms')} ms)" if ok else f"  - Maturity failed: {mat_res}")

    print("\nSeeding complete. Refresh YugabyteDB SQL Risk Dashboard in Streamlit Tab 2.")


if __name__ == "__main__":
    main()