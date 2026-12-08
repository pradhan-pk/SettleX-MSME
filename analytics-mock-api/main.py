import hashlib
import os
import re
import socket
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import subprocess
import httpx

import psycopg2
from psycopg2.extras import RealDictCursor
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="SettleX-MSME YugabyteDB SQL Analytics & DPI Mock Rails")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

YB_HOST = os.getenv("YB_HOST", "127.0.0.1")
YB_PORT = int(os.getenv("YB_PORT", "5433"))  # yugabyte-org1
YB_USER = os.getenv("YB_USER", "yugabyte")
YB_PASS = os.getenv("YB_PASS", "yugabyte")

KEYDB_NODES = {
    "org1_keydb": ("127.0.0.1", int(os.getenv("KEYDB_ORG1_PORT", "6479"))),
    "org2_keydb": ("127.0.0.1", int(os.getenv("KEYDB_ORG2_PORT", "6389"))),
}

_DISCOVERED_SOURCE: Optional[Dict[str, str]] = None


def yb_connect(dbname: str = "yugabyte"):
    return psycopg2.connect(
        host=YB_HOST,
        port=YB_PORT,
        user=YB_USER,
        password=YB_PASS,
        dbname=dbname,
        connect_timeout=5,
    )


def discover_yugabyte_state_table(force_refresh: bool = False) -> Optional[Dict[str, str]]:
    """Inspects YugabyteDB YSQL catalogs to find the exact database, table, and value column storing settlex-cc state."""
    global _DISCOVERED_SOURCE
    if _DISCOVERED_SOURCE and not force_refresh:
        return _DISCOVERED_SOURCE

    try:
        conn = yb_connect("yugabyte")
        cur = conn.cursor()
        cur.execute(
            "SELECT datname FROM pg_database WHERE datistemplate = false AND datname NOT IN ('postgres', 'system_platform');"
        )
        dbs = [r[0] for r in cur.fetchall()]
        cur.close()
        conn.close()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"YugabyteDB unreachable on {YB_HOST}:{YB_PORT}: {exc}")

    # Prioritize databases matching the channel name
    dbs.sort(key=lambda d: (0 if "settlex" in d.lower() else 1, d))

    for db in dbs:
        try:
            conn = yb_connect(db)
            cur = conn.cursor()
            cur.execute(
                """
                SELECT table_schema, table_name
                FROM information_schema.tables
                WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
                  AND table_type = 'BASE TABLE';
                """
            )
            tables = cur.fetchall()
            # Prefer tables matching chaincode name
            tables.sort(key=lambda t: (0 if "settlex" in t[1].lower() else 1, t[1]))

            for schema, table in tables:
                cur.execute(
                    """
                    SELECT column_name, data_type
                    FROM information_schema.columns
                    WHERE table_schema = %s AND table_name = %s;
                    """,
                    (schema, table),
                )
                cols = cur.fetchall()
                col_map = {c[0]: c[1] for c in cols}

                # # Identify likely value column (e.g., value, db_value, payload, state_value)
                # val_candidates = [
                #     c for c in col_map
                #     if any(k in c.lower() for k in ("val", "data", "doc", "json", "payload"))
                # ]
                # for val_col in val_candidates:
                #     dtype = col_map[val_col]
                #     text_expr = (
                #         f"convert_from(\"{val_col}\", 'UTF8')"
                #         if dtype == "bytea"
                #         else f"\"{val_col}\"::text"
                #     )
                #     try:
                #         cur.execute(
                #             f'SELECT COUNT(*) FROM "{schema}"."{table}" WHERE {text_expr} LIKE %s;',
                #             ('%"doc_type":"export_invoice"%',),
                #         )
                #         cnt = cur.fetchone()[0]
                #         if cnt > 0 or "settlex" in table.lower():
                #             _DISCOVERED_SOURCE = {
                #                 "database": db,
                #                 "schema": schema,
                #                 "table": table,
                #                 "value_column": val_col,
                #                 "data_type": dtype,
                #                 "text_expr": text_expr,
                #                 "row_count_hint": str(cnt),
                #             }
                #             cur.close()
                #             conn.close()
                #             return _DISCOVERED_SOURCE
                #     except Exception:
                #         conn.rollback()

                # Prioritize actual value columns and explicitly exclude metadata columns
                val_candidates = [
                    c for c in col_map
                    if "meta" not in c.lower()
                    and any(k in c.lower() for k in ("val", "doc", "json", "payload", "data"))
                ]
                val_candidates.sort(key=lambda c: (0 if "val" in c.lower() else 1, c))

                for val_col in val_candidates:
                    dtype = col_map[val_col]
                    text_expr = (
                        f'convert_from("{val_col}", \'UTF8\')'
                        if dtype == "bytea"
                        else f'"{val_col}"::text'
                    )
                    try:
                        cur.execute(
                            f'SELECT COUNT(*) FROM "{schema}"."{table}" '
                            f'WHERE {text_expr} LIKE %s AND {text_expr} LIKE %s;',
                            ('%"doc_type"%', '%export_invoice%'),
                        )
                        cnt = cur.fetchone()[0]
                        if cnt > 0:
                            _DISCOVERED_SOURCE = {
                                "database": db,
                                "schema": schema,
                                "table": table,
                                "value_column": val_col,
                                "data_type": dtype,
                                "text_expr": text_expr,
                                "row_count_hint": str(cnt),
                            }
                            cur.close()
                            conn.close()
                            return _DISCOVERED_SOURCE
                    except Exception:
                        conn.rollback()
            cur.close()
            conn.close()
        except Exception:
            continue

    return None


@app.get("/analytics/schema")
def inspect_schema(refresh: bool = True):
    source = discover_yugabyte_state_table(force_refresh=refresh)
    if not source:
        return {
            "discovered": False,
            "message": "No settlex-cc invoice rows found in YugabyteDB yet. Mint 1 invoice first, then refresh.",
        }
    return {"discovered": True, "source": source}


@app.get("/analytics/yugabyte-risk")
def yugabyte_live_sql_analytics():
    source = discover_yugabyte_state_table(force_refresh=False)
    if not source:
        source = discover_yugabyte_state_table(force_refresh=True)
    if not source:
        return {
            "ready": False,
            "message": "Mint your first RWA export invoice to populate YugabyteDB world state.",
            "exposure_by_gstin": [],
            "status_pipeline": [],
            "maturity_ladder": [],
        }

    fq_table = f'"{source["schema"]}"."{source["table"]}"'
    text_expr = source["text_expr"]

    base_cte = f"""
    WITH live_invoices AS (
        SELECT ({text_expr})::jsonb AS doc
        FROM {fq_table}
        WHERE left({text_expr}, 1) = '{{'
          AND ({text_expr})::jsonb ->> 'doc_type' = 'export_invoice'
    )
    """

    sql_exposure = base_cte + """
    SELECT
        doc ->> 'exporter_gstin' AS exporter_gstin,
        COUNT(*) AS invoice_count,
        ROUND(SUM((doc ->> 'amount_usd')::numeric), 2) AS total_usd,
        ROUND(SUM(COALESCE((doc ->> 'settled_amount_inr')::numeric, 0)), 2) AS settled_inr,
        SUM(CASE WHEN doc ->> 'status' IN ('FX_ESCROWED', 'INR_SETTLED_T0') THEN 1 ELSE 0 END) AS active_financed_count
    FROM live_invoices
    GROUP BY doc ->> 'exporter_gstin'
    ORDER BY total_usd DESC;
    """

    sql_pipeline = base_cte + """
    SELECT
        doc ->> 'status' AS status,
        COUNT(*) AS count,
        ROUND(SUM((doc ->> 'amount_usd')::numeric), 2) AS volume_usd,
        ROUND(SUM(COALESCE((doc ->> 'settled_amount_inr')::numeric, 0)), 2) AS settled_inr
    FROM live_invoices
    GROUP BY doc ->> 'status'
    ORDER BY volume_usd DESC;
    """

    sql_maturity = base_cte + """
    SELECT
        doc ->> 'invoice_key' AS invoice_key,
        doc ->> 'exporter_gstin' AS exporter_gstin,
        (doc ->> 'amount_usd')::numeric AS amount_usd,
        doc ->> 'maturity_date' AS maturity_date,
        doc ->> 'status' AS status,
        COALESCE(doc ->> 'winning_bank_msp', 'UNASSIGNED') AS winning_bank_msp
    FROM live_invoices
    ORDER BY doc ->> 'maturity_date' ASC;
    """

    t0 = time.perf_counter()
    conn = yb_connect(source["database"])
    cur = conn.cursor(cursor_factory=RealDictCursor)
    try:
        cur.execute(sql_exposure)
        exposure = [dict(r) for r in cur.fetchall()]
        cur.execute(sql_pipeline)
        pipeline = [dict(r) for r in cur.fetchall()]
        cur.execute(sql_maturity)
        maturity = [dict(r) for r in cur.fetchall()]
    finally:
        cur.close()
        conn.close()
    query_ms = round((time.perf_counter() - t0) * 1000, 2)

    return {
        "ready": True,
        "yugabyte_node": f"yugabyte-org1 ({YB_HOST}:{YB_PORT})",
        "state_table": f'{source["database"]}.{source["schema"]}.{source["table"]}',
        "query_latency_ms": query_ms,
        "executed_sql": sql_exposure.strip(),
        "exposure_by_gstin": exposure,
        "status_pipeline": pipeline,
        "maturity_ladder": maturity,
    }


def query_keydb_info(host: str, port: int) -> Dict[str, Any]:
    """Queries KeyDB over raw Redis RESP protocol (no external client library required)."""
    try:
        with socket.create_connection((host, port), timeout=2.0) as s:
            s.sendall(b"*1\r\n$4\r\nINFO\r\n")
            chunks = []
            s.settimeout(0.5)
            while True:
                try:
                    data = s.recv(4096)
                    if not data:
                        break
                    chunks.append(data)
                except socket.timeout:
                    break
        raw = b"".join(chunks).decode("utf-8", errors="ignore")
        metrics = {}
        for line in raw.splitlines():
            if ":" in line and not line.startswith("#"):
                k, v = line.split(":", 1)
                if k in (
                    "keydb_version",
                    "redis_version",
                    "connected_clients",
                    "used_memory_human",
                    "total_commands_processed",
                    "instantaneous_ops_per_sec",
                    "db0",
                ):
                    metrics[k] = v.strip()
        return {"reachable": True, "endpoint": f"{host}:{port}", "metrics": metrics}
    except Exception as exc:
        return {"reachable": False, "endpoint": f"{host}:{port}", "error": str(exc)}


@app.get("/telemetry/keydb")
def keydb_telemetry():
    return {
        name: query_keydb_info(host, port)
        for name, (host, port) in KEYDB_NODES.items()
    }


# -------------------- Mock External DPI & Banking Rails --------------------

class TradeDocVerifyReq(BaseModel):
    exporter_gstin: str
    shipping_bill_no: str
    invoice_irn: str
    amount_usd: float


@app.post("/mock/verify-trade-docs")
def verify_trade_docs(req: TradeDocVerifyReq):
    gstin_ok = bool(re.match(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$", req.exporter_gstin))
    digest = hashlib.sha256(
        f"{req.exporter_gstin}|{req.shipping_bill_no}|{req.invoice_irn}|{req.amount_usd}".encode()
    ).hexdigest()
    return {
        "verified": gstin_ok and len(req.shipping_bill_no) >= 5 and len(req.invoice_irn) >= 8,
        "gstin_format_valid": gstin_ok,
        "gstn_irn_status": "ACTIVE_SIGNED" if gstin_ok else "INVALID_GSTIN",
        "icegate_leo_status": "LET_EXPORT_ORDER_GRANTED",
        "port_of_loading": "INNSA1 (Nhava Sheva / JNPT)",
        "oracle_attestation_hash": digest,
        "verified_at": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/mock/citi-fx-quote")
def citi_fx_quote(amount_usd: float = 50000.0):
    interbank_rate = 84.35
    citi_wholesale_rate = 84.18
    retail_board_rate = 82.90
    citi_discount_bps = 45
    net_citi_inr = round(amount_usd * citi_wholesale_rate * (1 - citi_discount_bps / 10000), 2)
    retail_inr = round(amount_usd * retail_board_rate, 2)
    return {
        "pair": "USD/INR",
        "interbank_mid": interbank_rate,
        "citi_wholesale_rate": citi_wholesale_rate,
        "citi_discount_bps": citi_discount_bps,
        "retail_bank_board_rate": retail_board_rate,
        "estimated_citi_payout_inr": net_citi_inr,
        "estimated_msme_savings_inr": round(max(net_citi_inr - retail_inr, 0), 2),
        "quote_valid_seconds": 120,
    }


class UPIPayoutReq(BaseModel):
    exporter_gstin: str
    exporter_vpa: str = "msme.exports@okhdfcbank"
    amount_inr: float


@app.post("/mock/npci-upi-payout")
def npci_upi_payout(req: UPIPayoutReq):
    utr = f"NPCIUPI{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:6].upper()}"
    return {
        "rail": "NPCI UPI / Wholesale e-Rupee T+0",
        "status": "SUCCESS",
        "upi_transaction_id": utr,
        "beneficiary_vpa": req.exporter_vpa,
        "credited_amount_inr": round(req.amount_inr, 2),
        "settlement_cycle": "T+0 (Instant Finality)",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


PROMETHEUS_NODES = {
    "lp1_org1": {"role": "Lite Peer (Org1)", "url": "http://127.0.0.1:9444/metrics"},
    "lp1_org2": {"role": "Lite Peer (Org2)", "url": "http://127.0.0.1:9445/metrics"},
    "cp_org1":  {"role": "Committing Peer (Org1)", "url": "http://127.0.0.1:9454/metrics"},
    "cp_org2":  {"role": "Committing Peer (Org2)", "url": "http://127.0.0.1:9455/metrics"},
    "orderer":  {"role": "Raft Orderer", "url": "http://127.0.0.1:9443/metrics"},
}

VS_CONTAINERS = {
    "vs1_org1": {"role": "Stateless Validation Service (Org1)", "container": "vs1.org1", "endpoint": "localhost:7071"},
    "vs1_org2": {"role": "Stateless Validation Service (Org2)", "container": "vs1.org2", "endpoint": "localhost:9071"},
}

RELEVANT_PREFIXES = (
    "dbcallsql_",
    "sql_",
    "keydb",
    "endorser_",
    "ledger_",
    "grpc_server_",
    "vscc_",
    "validat",
    "chaincode_",
    "go_goroutines",
)


def parse_prometheus_text(raw_text: str) -> Dict[str, Any]:
    """Case-insensitive Prometheus parser capturing Drunix SQL/KeyDB + Fabric peer metrics."""
    totals: Dict[str, float] = {}
    samples: List[str] = []

    for line in raw_text.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.rsplit(" ", 1)
        if len(parts) != 2:
            continue
        metric_expr, val_str = parts[0].strip(), parts[1].strip()
        metric_name = metric_expr.split("{", 1)[0]
        lname = metric_name.lower()

        if not lname.startswith(RELEVANT_PREFIXES):
            continue

        try:
            val = float(val_str)
        except ValueError:
            continue

        if not lname.endswith(("_bucket", "_sum")):
            totals[metric_name] = round(totals.get(metric_name, 0.0) + val, 2)

        if val > 0 and not lname.endswith("_bucket") and len(samples) < 50:
            samples.append(f"{metric_expr} {val_str}")

    return {"totals": totals, "active_samples": samples}


def inspect_vs_container(container_name: str, role: str, endpoint: str) -> Dict[str, Any]:
    """Reads live container state and recent verification logs from Drunix Validation Service pods."""
    try:
        state_res = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Status}}", container_name],
            capture_output=True,
            text=True,
            timeout=3,
        )
        status = state_res.stdout.strip()
        running = status == "running"

        log_res = subprocess.run(
            ["docker", "logs", "--tail", "15", container_name],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=3,
        )
        recent_logs = [ln for ln in log_res.stdout.splitlines() if ln.strip()]
        return {
            "reachable": running,
            "role": role,
            "endpoint": endpoint,
            "container_status": status or "unknown",
            "recent_logs": recent_logs[-10:],
        }
    except Exception as exc:
        return {
            "reachable": False,
            "role": role,
            "endpoint": endpoint,
            "error": str(exc),
            "recent_logs": [],
        }


@app.get("/telemetry/prometheus")
def drunix_prometheus_metrics():
    """Scrapes live Prometheus metrics (LP, CP, Orderer) and live container logs (VS1 Org1/Org2)."""
    nodes_out: Dict[str, Any] = {}
    with httpx.Client(timeout=2.5) as client:
        for key, cfg in PROMETHEUS_NODES.items():
            try:
                resp = client.get(cfg["url"])
                if resp.status_code == 200:
                    parsed = parse_prometheus_text(resp.text)
                    nodes_out[key] = {
                        "reachable": True,
                        "role": cfg["role"],
                        "endpoint": cfg["url"],
                        "totals": parsed["totals"],
                        "active_samples": parsed["active_samples"],
                    }
                else:
                    nodes_out[key] = {
                        "reachable": False,
                        "role": cfg["role"],
                        "endpoint": cfg["url"],
                        "error": f"HTTP {resp.status_code}",
                    }
            except Exception as exc:
                nodes_out[key] = {
                    "reachable": False,
                    "role": cfg["role"],
                    "endpoint": cfg["url"],
                    "error": str(exc),
                }

    vs_nodes = {
        key: inspect_vs_container(cfg["container"], cfg["role"], cfg["endpoint"])
        for key, cfg in VS_CONTAINERS.items()
    }

    def pick(node_key: str, candidates: Tuple[str, ...]) -> float:
        totals = nodes_out.get(node_key, {}).get("totals", {})
        for c in candidates:
            if c in totals:
                return totals[c]
        return 0.0

    summary = {
        "lp1_org1_endorsements": pick("lp1_org1", ("endorser_proposals_received", "endorser_successful_proposals", "grpc_server_unary_requests_completed")),
        "lp1_org2_endorsements": pick("lp1_org2", ("endorser_proposals_received", "endorser_successful_proposals", "grpc_server_unary_requests_completed")),
        "cp_org1_sql_writes": pick("cp_org1", ("DBcallSql_DBcall", "SQL_SQLDBCallTime_count")),
        "cp_org1_block_height": pick("cp_org1", ("ledger_blockchain_height",)),
        "vs_online_count": sum(1 for v in vs_nodes.values() if v.get("reachable")),
    }

    return {
        "scraped_at": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "nodes": nodes_out,
        "validation_services": vs_nodes,
    }