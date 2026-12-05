#!/usr/bin/env python3
"""
Multi-Day Historical Follow-Through Tracker
Runs after market close (16:10 EST) to evaluate the trading performance of morning gappers.
- Reads picks from ./reports/gappers.json
- Downloads 1-minute intraday data via yfinance across regular market hours (09:30 - 16:00 EST)
- Computes: open_price, first_30m_change_pct, hit_plus_2pct, minutes_to_day_high, dump_warning
- Appends historical performance metrics to ./data/gappers_history.csv
"""

import datetime
import json
import os
import sys
from pathlib import Path
import pandas as pd
import yfinance as yf

# Local engine imports
sys.path.insert(0, str(Path(__file__).resolve().parent))
from small_cap_gappers import enrich_history_with_11d_scores, generate_discord_edge_table_embed, post_discord_webhook_chunked

def track_follow_through():
    script_dir = Path(__file__).resolve().parent
    project_root = script_dir.parent
    reports_dir = project_root / "reports"
    data_dir = project_root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    gappers_json_file = reports_dir / "gappers.json"
    history_csv_file = data_dir / "gappers_history.csv"

    print("=" * 65)
    print("Executing Small-Cap Follow-Through Performance Tracker...")
    print("=" * 65)

    if not gappers_json_file.exists():
        print(f"[!] Gappers file not found: {gappers_json_file}")
        sys.exit(0)

    with open(gappers_json_file, "r", encoding="utf-8") as f:
        gappers = json.load(f)

    if not gappers:
        print("[*] No gappers found in gappers.json. Nothing to track.")
        return

    catalysts_file = reports_dir / "catalysts.json"
    known_catalysts = {}
    if catalysts_file.exists():
        try:
            with open(catalysts_file, "r", encoding="utf-8") as f:
                known_catalysts = json.load(f)
        except Exception:
            known_catalysts = {}

    print(f"[*] Analyzing follow-through for {len(gappers)} stock(s)...")

    new_rows = []

    for item in gappers:
        ticker = item.get("name") or item.get("ticker", "").split(":")[-1]
        company = item.get("description", ticker)
        pm_gap_pct = item.get("premarket_change", 0.0)
        pm_vol = item.get("premarket_volume", 0)
        float_shares = item.get("float_shares_outstanding")

        print(f"\n[*] Fetching 1-minute regular hours data for {ticker}...")
        try:
            # Fetch 1-minute intraday data without prepost to focus on regular hours
            hist = yf.Ticker(ticker).history(period="1d", interval="1m", prepost=False)
            if hist.empty:
                # Fallback to period='5d' and take the most recent day
                hist = yf.Ticker(ticker).history(period="5d", interval="1m", prepost=False)
        except Exception as e:
            print(f"[!] yfinance query failed for {ticker}: {e}")
            continue

        if hist.empty:
            print(f"[!] No intraday 1m data available for {ticker}. Skipping.")
            continue

        # Ensure index has timezone and convert to America/New_York
        if hist.index.tz is None:
            hist.index = hist.index.tz_localize("America/New_York")
        else:
            hist.index = hist.index.tz_convert("America/New_York")

        # Focus on regular market hours: 09:30 to 16:00
        most_recent_date = hist.index[-1].date()
        day_df = hist[
            (hist.index.date == most_recent_date)
            & (hist.index.time >= datetime.time(9, 30))
            & (hist.index.time <= datetime.time(16, 0))
        ].copy()

        if day_df.empty:
            day_df = hist[hist.index.date == most_recent_date].copy()

        if day_df.empty:
            print(f"[!] Could not isolate market session bars for {ticker}. Skipping.")
            continue

        # 1. 09:30 regular session open price
        open_price = float(day_df.iloc[0]["Open"])
        day_high = float(day_df["High"].max())
        day_low = float(day_df["Low"].min())
        close_price = float(day_df.iloc[-1]["Close"])
        session_date_str = most_recent_date.strftime("%Y-%m-%d")

        # 2. first_30m_change_pct (% change from 09:30 open to 10:00 close)
        first_30m_df = day_df[day_df.index.time <= datetime.time(10, 0)]
        if not first_30m_df.empty:
            close_1000 = float(first_30m_df.iloc[-1]["Close"])
        else:
            close_1000 = float(day_df.iloc[min(29, len(day_df) - 1)]["Close"])
        first_30m_change_pct = round(((close_1000 - open_price) / open_price) * 100, 2)

        # 3. hit_plus_2pct ("Yes" if high of the day was >= +2% above open price, otherwise "No")
        hit_plus_2pct = "Yes" if day_high >= (open_price * 1.02) else "No"

        # 4. minutes_to_day_high (minutes from 09:30 open until the peak high was printed)
        high_timestamp = day_df["High"].idxmax()
        open_timestamp = day_df.index[0]
        minutes_to_day_high = max(0, int((high_timestamp - open_timestamp).total_seconds() / 60))

        # 5. dump_warning ("CRITICAL DUMP" if stock never exceeded open price (+0.2% buffer), otherwise "Held/Pushed")
        dump_warning = "CRITICAL DUMP" if day_high <= (open_price * 1.002) else "Held/Pushed"

        # 6. Advanced quantitative parameters
        max_gain_pct = round(((day_high - open_price) / open_price) * 100, 2)
        day_return_pct = round(((close_price - open_price) / open_price) * 100, 2)
        fade_from_high_pct = round(((close_price - day_high) / day_high) * 100, 2)
        day_range_pct = round(((day_high - day_low) / day_low) * 100, 2) if day_low > 0 else 0.0
        day_volume = int(day_df["Volume"].sum()) if "Volume" in day_df else 0
        float_turnover_x = round(day_volume / float(float_shares), 1) if (float_shares and float(float_shares) > 0 and day_volume > 0) else None

        # Catalyst categorization (prefer verified reports/catalysts.json, fallback to heuristic)
        t_upper = ticker.upper()
        intel = known_catalysts.get(t_upper, {}) if known_catalysts else {}
        if intel.get("category"):
            catalyst_category = intel["category"]
        else:
            cat_lower = (company or "").lower()
            if any(w in cat_lower for w in ["therapeutics", "pharma", "bio", "health", "medical", "clinical"]) or t_upper in ["TCRT", "SPRC", "PFAI", "LUNG", "LPCN", "MEDS", "NXL"]:
                catalyst_category = "Biotech / Pharma"
            elif any(w in cat_lower for w in ["tech", "ai", "labs", "software", "computing", "cloud", "semiconductor"]) or t_upper in ["XLAB", "MNDR", "GIXI", "POET", "VEEA", "SMX"]:
                catalyst_category = "AI / Tech / Hardware"
            elif any(w in cat_lower for w in ["crypto", "bitcoin", "blockchain"]) or t_upper in ["AEHL", "AMOD"]:
                catalyst_category = "Crypto / Treasury"
            elif any(w in cat_lower for w in ["capital", "acquisition", "holding", "merger", "nasdaq", "compliance"]) or t_upper in ["NCPL", "CYCU", "BMMX"]:
                catalyst_category = "Compliance / Uplisting"
            else:
                catalyst_category = "Contract / Momentum"

        pm_float_turnover_pct = round((pm_vol / float(float_shares)) * 100, 1) if (float_shares and float(float_shares) > 0 and pm_vol) else 0.0
        session_phase = "ORB (9:30-10:00 AM)" if (minutes_to_day_high is not None and minutes_to_day_high <= 30) else ("Midday Consolidation" if (minutes_to_day_high is not None and minutes_to_day_high <= 150) else "Afternoon Continuation")
        catalyst_tag = intel.get("catalyst_tag") or ("Hard News" if catalyst_category in ["Biotech / Pharma", "AI / Tech / Hardware", "Compliance / Uplisting"] else "Technical Momentum")
        short_interest_pct = round(float(item.get("short_interest_pct", 15.0)), 1)
        rs_spy_pct = round(day_return_pct, 1)

        row = {
            "date": session_date_str,
            "ticker": ticker,
            "company": company,
            "catalyst_category": catalyst_category,
            "premarket_gap_pct": round(float(pm_gap_pct), 2),
            "premarket_volume": int(pm_vol) if pm_vol else None,
            "float_shares": int(float_shares) if float_shares else None,
            "open_price": round(open_price, 4),
            "day_high": round(day_high, 4),
            "day_low": round(day_low, 4),
            "close_price": round(close_price, 4),
            "max_gain_pct": max_gain_pct,
            "day_return_pct": day_return_pct,
            "fade_from_high_pct": fade_from_high_pct,
            "day_range_pct": day_range_pct,
            "day_volume": day_volume,
            "float_turnover_x": float_turnover_x,
            "first_30m_change_pct": first_30m_change_pct,
            "hit_plus_2pct": hit_plus_2pct,
            "minutes_to_day_high": minutes_to_day_high,
            "dump_warning": dump_warning,
            "relative_volume_10d_calc": round(float(item.get("relative_volume_10d_calc", 1.0)), 1) if item.get("relative_volume_10d_calc") else None,
            "short_interest_pct": short_interest_pct,
            "pm_float_turnover_pct": pm_float_turnover_pct,
            "rs_spy_pct": rs_spy_pct,
            "session_phase": session_phase,
            "catalyst_tag": catalyst_tag,
        }
        new_rows.append(row)

        print(f"  -> {ticker}: Open=${open_price:.2f} | High=${day_high:.2f} | Close=${close_price:.2f} | MaxRun={max_gain_pct:+.1f}% | DayVol={day_volume:,} ({float_turnover_x}x Float)")
        print(f"     30m: {first_30m_change_pct:+.2f}% | DayRet: {day_return_pct:+.2f}% | Fade: {fade_from_high_pct:.1f}% | +2% Breakout: {hit_plus_2pct} | Status: {dump_warning}")

    if not new_rows:
        print("[!] No new follow-through records computed.")
        return

    new_df = pd.DataFrame(new_rows)

    # Append to existing history without duplicating (date, ticker)
    if history_csv_file.exists():
        existing_df = pd.read_csv(history_csv_file)
        # Drop previous record for the same date & ticker if re-run on the same day
        combined_df = pd.concat([existing_df, new_df], ignore_index=True)
        combined_df.drop_duplicates(subset=["date", "ticker"], keep="last", inplace=True)
    else:
        combined_df = new_df

    combined_df.sort_values(by=["date", "premarket_gap_pct"], ascending=[False, False], inplace=True)
    combined_df.to_csv(history_csv_file, index=False)
    print(f"\n[+] Successfully saved follow-through records to: {history_csv_file}")
    print(f"[+] Total historical records logged: {len(combined_df)}")

    # Synchronize updated historical records directly into index.html and reports/dashboard.html
    try:
        import re
        history_records = combined_df.where(pd.notnull(combined_df), None).to_dict(orient="records")
        enrich_history_with_11d_scores(history_records)
        history_json_str = json.dumps(history_records)
        for target_html in [project_root / "index.html", reports_dir / "dashboard.html"]:
            if target_html.exists():
                html_text = target_html.read_text(encoding="utf-8")
                updated_html = re.sub(
                    r"const RAW_HISTORY = .*?;",
                    f"const RAW_HISTORY = {history_json_str};",
                    html_text,
                    count=1
                )
                target_html.write_text(updated_html, encoding="utf-8")
                print(f"[+] Synchronized {target_html.name} with updated follow-through history ({len(history_records)} records).")
    except Exception as e:
        print(f"[!] Warning: Failed to sync HTML dashboards with new history: {e}")

    # Send End-of-Day Follow-Through Summary to Discord
    env_file = project_root / ".env"
    if env_file.exists():
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip("\"'"))

    webhook_url = os.environ.get("DISCORD_TRACKER_WEBHOOK_URL") or os.environ.get("DISCORD_WEBHOOK_URL", "")
    if webhook_url:
        try:
            win_count = (new_df["hit_plus_2pct"] == "Yes").sum()
            dump_count = (new_df["dump_warning"] == "CRITICAL DUMP").sum()
            fields = []
            for _, r in new_df.iterrows():
                dump_icon = "🚨" if r["dump_warning"] == "CRITICAL DUMP" else "✅"
                hit_icon = "🎯" if r["hit_plus_2pct"] == "Yes" else "❌"
                fields.append(
                    {
                        "name": f"{r['ticker']} — {r['company']}",
                        "value": (
                            f"• Open: **${r['open_price']:.2f}** | Day High: **${r['day_high']:.2f}** | Close: **${r['close_price']:.2f}**\n"
                            f"• 30m Change: **{r['first_30m_change_pct']:+.2f}%** | Peak High: **{r['minutes_to_day_high']:.0f}m**\n"
                            f"• {hit_icon} +2% Breakout: **{r['hit_plus_2pct']}** | {dump_icon} Status: `{r['dump_warning']}`"
                        ),
                        "inline": False,
                    }
                )
            embeds_list = []
            # Split fields into batches of at most 10 so no single embed exceeds Discord's 25-field / 6000-char caps
            for f_start in range(0, len(fields), 10):
                chunk_fields = fields[f_start:f_start + 10]
                is_first = f_start == 0
                embeds_list.append(
                    {
                        "title": f"📊 Session Results ({most_recent_date.strftime('%Y-%m-%d')})" if is_first else f"📊 Session Results ({most_recent_date.strftime('%Y-%m-%d')}) — Cont.",
                        "description": f"**Win Rate (+2% Breakout):** {win_count}/{len(new_df)} ({win_count/len(new_df)*100:.0f}%)\n**Critical Dumps:** {dump_count}/{len(new_df)}" if is_first else "",
                        "color": 1096065 if dump_count == 0 else 16717380,
                        "fields": chunk_fields,
                        "footer": {"text": "Antigravity End-of-Day Follow-Through Engine"},
                    }
                )
            try:
                table_embed = generate_discord_edge_table_embed(gappers, known_catalysts=known_catalysts)
                if table_embed:
                    embeds_list.append(table_embed)
            except Exception as e:
                print(f"[!] Warning: Failed to generate edge table for follow-through: {e}")

            ok = post_discord_webhook_chunked(
                webhook_url=webhook_url,
                content="🔔 **Market-Close Momentum Follow-Through Scorecard**\n🌐 **Interactive Web Dashboard:** https://crazynutp.github.io/Trial1/",
                embeds=embeds_list,
                timeout=15,
            )
            if ok:
                print("[+] Dispatched follow-through scorecard to Discord webhook.")
            else:
                print("[!] Discord scorecard delivery failed. See error above.", file=sys.stderr)
        except Exception as e:
            print(f"[!] Warning: Failed to send Discord scorecard: {e}", file=sys.stderr)

    return combined_df

if __name__ == "__main__":
    track_follow_through()
