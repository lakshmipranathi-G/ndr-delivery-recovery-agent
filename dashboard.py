"""
Dellivery NDR Recovery — Operations Dashboard

Run with:
    streamlit run dashboard.py

Requires the FastAPI backend to be running on localhost:8000.
"""

from __future__ import annotations

import requests
import streamlit as st

API_BASE = "http://localhost:8000"

st.set_page_config(
    page_title="Dellivery NDR Dashboard",
    page_icon="📦",
    layout="wide",
)

st.title("📦 Dellivery NDR Recovery — Operations Dashboard")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get(path: str) -> dict | list | None:
    try:
        r = requests.get(f"{API_BASE}{path}", timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        st.error(f"API error: {exc}")
        return None


def _post(path: str, payload: dict) -> dict | None:
    try:
        r = requests.post(f"{API_BASE}{path}", json=payload, timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        st.error(f"API error: {exc}")
        return None


# ---------------------------------------------------------------------------
# Metrics strip
# ---------------------------------------------------------------------------

metrics = _get("/api/dashboard/metrics")

if metrics:
    c1, c2, c3, c4, c5, c6, c7 = st.columns(7)
    c1.metric("Total NDRs", metrics["total_conversations"])
    c2.metric("Resolved ✅", metrics["resolved"])
    c3.metric("RTO 🔄", metrics["rto"])
    c4.metric("Opted Out 🚫", metrics["opted_out"])
    c5.metric("Escalated 👤", metrics["escalated"])
    c6.metric("Rescue Rate", f"{metrics['rescue_rate_pct']}%")
    c7.metric("Avg Cost/Rescue", f"${metrics['avg_cost_per_rescue_usd']:.5f}")

st.divider()

# ---------------------------------------------------------------------------
# Conversation list
# ---------------------------------------------------------------------------

col_left, col_right = st.columns([1, 2])

with col_left:
    st.subheader("Conversations")

    conversations = _get("/api/dashboard/conversations") or []

    if not conversations:
        st.info("No conversations yet.")
    else:
        # Status colour map
        STATUS_EMOJI = {
            "open": "🔵",
            "resolved": "✅",
            "rto": "🔄",
            "opt_out": "🚫",
            "escalated": "🔴",
            "no_reply": "⏳",
        }

        selected_id = st.session_state.get("selected_conv_id")

        for conv in conversations:
            emoji = STATUS_EMOJI.get(conv["status"], "❓")
            label = (
                f"{emoji} {conv['awb']} | {conv.get('brand','') or ''} "
                f"| {conv['reason_code'] or ''} | {conv['status']}"
            )
            if st.button(label, key=conv["id"]):
                st.session_state["selected_conv_id"] = conv["id"]
                selected_id = conv["id"]

# ---------------------------------------------------------------------------
# Conversation detail
# ---------------------------------------------------------------------------

with col_right:
    conv_id = st.session_state.get("selected_conv_id")

    if conv_id:
        detail = _get(f"/api/dashboard/conversations/{conv_id}")

        if detail:
            st.subheader(f"Shipment {detail['awb']} — {detail['brand'] or ''}")

            info_cols = st.columns(4)
            info_cols[0].markdown(f"**Status:** {detail['status']}")
            info_cols[1].markdown(f"**Reason:** {detail['reason_code'] or '—'}")
            info_cols[2].markdown(f"**Escalated:** {'Yes 🔴' if detail['escalated'] else 'No'}")
            info_cols[3].markdown(f"**Est. cost:** ${detail['estimated_cost_usd']:.5f}")

            # Escalate button
            if not detail["escalated"]:
                if st.button("🔴 Escalate to ops team", key=f"esc_{conv_id}"):
                    result = _post(f"/api/dashboard/conversations/{conv_id}/escalate", {})
                    if result and result.get("ok"):
                        st.success("Conversation escalated.")
                        st.rerun()

            st.markdown("---")
            st.markdown("**Conversation history**")

            for msg in detail["messages"]:
                role = msg["role"]
                text = msg["text"]
                ts = msg.get("created_at", "")[:19].replace("T", " ")
                if role == "agent":
                    st.markdown(
                        f"<div style='background:#e8f4f8;padding:8px 12px;border-radius:8px;"
                        f"margin:4px 0'><b>🤖 Agent</b> <small style='color:grey'>{ts}</small><br>{text}</div>",
                        unsafe_allow_html=True,
                    )
                else:
                    st.markdown(
                        f"<div style='background:#f0f0f0;padding:8px 12px;border-radius:8px;"
                        f"margin:4px 0;text-align:right'><b>👤 Customer</b> <small style='color:grey'>{ts}</small><br>{text}</div>",
                        unsafe_allow_html=True,
                    )

            if detail["actions"]:
                st.markdown("---")
                st.markdown("**TMS Actions**")
                for act in detail["actions"]:
                    status_icon = {"success": "✅", "failed": "❌", "uncertain": "⚠️", "pending": "⏳"}.get(
                        act["status"], "❓"
                    )
                    st.markdown(
                        f"{status_icon} **{act['action_type']}** — {act['status']} "
                        f"<small style='color:grey'>{act.get('created_at','')[:19]}</small>",
                        unsafe_allow_html=True,
                    )
                    if act.get("notes"):
                        st.caption(f"⚠️ {act['notes']}")

            if detail.get("ndr_snapshot"):
                with st.expander("NDR snapshot"):
                    snap = {k: v for k, v in detail["ndr_snapshot"].items() if k != "_eval_key_hint"}
                    st.json(snap)
    else:
        st.info("Select a conversation on the left to view details.")
