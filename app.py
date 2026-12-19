import sys, os, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd
import streamlit as st
import inventory as inv, ai, documents as docs_, pcb_bom as pcb, store, tasks, purchasing, ceo, notify, assistant, reports, delegation

DATA = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(DATA, "approvals_log.csv")
COMPANY_GSTIN = os.getenv("COMPANY_GSTIN", "27AALCM6265F1Z6")

st.set_page_config(page_title="Botics AI Procurement Assistant", layout="wide")

# Optional password for shared copies: set BOTICS_PASSWORD before starting (see README "Sharing").
_pw = os.getenv("BOTICS_PASSWORD", "")
if _pw and not st.session_state.get("authed"):
    import hmac
    st.title("Botics AI 360")
    entered = st.text_input("Password", type="password", key="gate_pw")
    if st.button("Open", key="gate_btn"):
        if hmac.compare_digest(entered.encode(), _pw.encode()):
            st.session_state["authed"] = True
            st.rerun()
        else:
            st.error("Wrong password.")
    st.stop()
st.title("Botics AI Procurement Assistant (demo)")
st.caption("Sample data only. Calculations are plain Python; AI is used only for drafting and reading quotes. "
           f"AI status: {'ON (' + ai.PROVIDER + ')' if ai.ai_available() else 'OFF (template mode)'}")

store.init()
tasks.init()
delegation.init()
purchasing.init()
ceo.init()
notify.init()
assistant.init()
ceo.compliance_sync()
ceo.payments_sync()
ceo.renewals_sync()
notify.escalate_overdue()
delegation.followups()
_b = tasks.briefing()
st.caption(f"To-do: {len(_b['overdue'])} overdue, {len(_b['today'])} due today, {_b['open']} open (see tab 8)")
components, bom, suppliers = inv.load_data(DATA)
tab0, tab1, tab2, tab3, tab4, tab5, tab6, tab7, tab8, tab9, tab10, tab11, tab12, tab13, tab14 = st.tabs(["CEO Home", "1. Inventory & BOM", "2. Production check", "3. RFQ draft", "4. Quotes & approval", "5. Invoices", "6. PCB BOMs", "7. Stock & prices", "8. To-do & calendar", "9. Purchase orders", "10. Projects", "11. Meetings & decisions", "12. Compliance & payments", "13. Reports, workload & renewals", "14. Team tasks"])

with tab1:
    st.subheader("Components and stock")
    st.dataframe(components, width="stretch")
    st.subheader("Bill of Materials")
    st.dataframe(bom, width="stretch")
    st.subheader("Suppliers")
    st.dataframe(suppliers, width="stretch")
    st.info("Edit the CSV files next to app.py to use your own data.")

with tab2:
    products = bom[["product_id", "product_name"]].drop_duplicates().set_index("product_id")
    pid = st.selectbox("Product", products.index,
                       format_func=lambda x: f"{x} - {products.loc[x, 'product_name']}")
    qty = st.number_input("Number of units to manufacture", min_value=1, value=100, step=10)
    short = inv.calculate_shortage(components, bom, pid, qty)
    st.session_state.update(shortage=short, qty=qty, pid=pid)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Material cost per unit", f"₹{inv.material_cost_per_unit(components, bom, pid):,.0f}")
    c2.metric("Max units from current stock", inv.max_kits_possible(components, bom, pid))
    c3.metric("Total material cost", f"₹{(short['required'] * short['unit_price']).sum():,.0f}")
    c4.metric("Additional purchase value", f"₹{short['shortage_cost'].sum():,.0f}")
    st.dataframe(short.style.apply(
        lambda r: ["background-color:#ffd6d6; color:#000" if r["shortage"] > 0 else "" for _ in r], axis=1),
        width="stretch")
    if short["shortage"].sum() == 0:
        st.success("No shortages: you can manufacture this quantity from current stock.")

with tab3:
    short = st.session_state.get("shortage")
    if short is None or short["shortage"].sum() == 0:
        st.info("Run a production check with shortages in tab 2 first.")
    else:
        st.write("Suppliers that can cover the shortages:")
        st.dataframe(inv.suppliers_for(short, suppliers), width="stretch")
        if st.button("Draft RFQ email"):
            st.session_state["rfq"] = ai.draft_rfq(short)
        if "rfq" in st.session_state:
            st.text_area("RFQ email (review before sending; the demo never sends email)",
                         st.session_state["rfq"], height=350)
            if st.button("Add follow-up task: review and send RFQ"):
                n_short = int((short["shortage"] > 0).sum())
                tasks.add_task(f"Review and send RFQ ({n_short} components short for {st.session_state['qty']} units)",
                               datetime.date.today() + datetime.timedelta(days=1), "high", source="procurement",
                               source_ref=f"rfq:{st.session_state['pid']}:{st.session_state['qty']}")
                st.success("Task added (tab 8).")

with tab4:
    st.write("Compare supplier quotations and record a decision.")
    source = st.radio("Quotation source", ["Use sample quotes", "Paste supplier emails (needs AI)"], horizontal=True)
    quotes = None
    if source == "Use sample quotes":
        quotes = pd.read_csv(os.path.join(DATA, "sample_quotes.csv"))
    else:
        text = st.text_area("Paste quotation text from one or more suppliers", height=200)
        n = st.number_input("Quantity quoted", min_value=1, value=500)
        if st.button("Extract quotes") and text:
            if not ai.ai_available():
                st.warning("Set AI_PROVIDER to enable extraction (see README).")
            else:
                st.session_state["extracted"] = ai.extract_quotes(text, n)
        quotes = st.session_state.get("extracted")
    if quotes is not None:
        comp = inv.compare_quotes(quotes)
        st.dataframe(comp, width="stretch")
        best = comp.iloc[0]
        st.success(f"Recommendation: {best['supplier']} (score {best['score']}, total ₹{best['total']:,.0f}). "
                   "Weights: price 40%, quality 30%, delivery 20%, payment terms 10%.")
        b1, b2, _ = st.columns([1, 1, 4])
        for label, col in (("Approve", b1), ("Reject", b2)):
            if col.button(label):
                row = pd.DataFrame([{"time": datetime.datetime.now().isoformat(timespec="seconds"),
                                     "supplier": best["supplier"], "total": best["total"], "decision": label}])
                row.to_csv(LOG, mode="a", header=not os.path.exists(LOG), index=False)
                st.toast(f"{label}: {best['supplier']}")
    if quotes is not None:
        st.markdown("**Turn the recommendation into a purchase order** (it waits for approval in tab 9)")
        po_item = st.text_input("Item being purchased", "Microcontroller")
        if st.button("Create purchase order from recommended quote"):
            po_no = purchasing.create_po(best["supplier"], [(po_item, best["quantity"], best["unit_price"])],
                                         expected=datetime.date.today() + datetime.timedelta(days=int(best["delivery_days"])),
                                         notes="Created from quote comparison")
            st.success(f"Created {po_no}, pending approval (tab 9).")
    if os.path.exists(LOG):
        st.subheader("Decision log")
        st.dataframe(pd.read_csv(LOG), width="stretch")

ICON = {"ok": "✅", "warn": "⚠️", "error": "❌"}

with tab5:
    st.write("Upload supplier invoices and payment receipts (text-based PDFs). Files stay on this computer.")
    files = st.file_uploader("PDF files", type="pdf", accept_multiple_files=True, key="inv")
    if files:
        docs = [docs_.parse_pdf(f.getvalue(), f.name) for f in files]
        dups = docs_.find_duplicates(docs)
        checks_by_file, rows = {}, []
        for d in docs:
            ch = docs_.check_invoice(d, COMPANY_GSTIN)
            checks_by_file[d["file"]] = ch
            levels = {lv for lv, _ in ch}
            if d["file"] in dups:
                status = f"DUPLICATE of {dups[d['file']]}"
            elif d["type"] == "invoice" and store.is_posted(d):
                status = "Already added to stock"
            elif d["type"] == "receipt":
                status = "Receipt only: tax invoice missing"
            elif "error" in levels:
                status = "Errors found"
            else:
                status = "OK, with warnings" if "warn" in levels else "OK"
            rows.append({"File": d["file"], "Type": d["type"], "Vendor": d["supplier"], "Number": d["number"],
                         "Date": d["date"], "Total (₹)": d["total"], "Status": status})
        st.dataframe(pd.DataFrame(rows), width="stretch")
        tasks.auto_from_invoices(docs, dups, checks_by_file)
        for d in docs:
            with st.expander(d["file"]):
                if d["lines"]:
                    st.dataframe(pd.DataFrame(d["lines"]), width="stretch")
                for lv, msg in checks_by_file[d["file"]]:
                    st.markdown(f"{ICON[lv]} {msg}")
                if d["file"] in dups:
                    st.markdown(f"❌ Same supplier GSTIN and invoice number as **{dups[d['file']]}**. "
                                "The files are not byte-identical (different file hash), so a file-hash check alone would miss this.")
                name, folder = docs_.filing_info(d)
                if name and d["type"] == "invoice":
                    st.code(f"{folder}\n{name}", language=None)
                if d["type"] == "invoice" and d["file"] not in dups and d["lines"]:
                    if store.is_posted(d):
                        st.info("This invoice has already been added to stock.")
                    else:
                        goods = [l for l in d["lines"] if store.is_goods(l)]
                        has_err = any(lv == "error" for lv, _ in checks_by_file[d["file"]])
                        pick = st.selectbox("Link to a purchase order (optional)", ["(none)"] + purchasing.open_pos(), key="po_" + d["file"])
                        if pick == "(none)":
                            tbl = pd.DataFrame({"Add": True, "Description": [l["description"][:60] for l in goods],
                                                "Qty": [l["qty"] for l in goods], "Unit price (ex-GST)": [l["rate"] for l in goods],
                                                "Stock item": [store.suggest(d, l) for l in goods]})
                            st.markdown("**Add to stock** (delivery and other services are skipped)")
                            edt = st.data_editor(tbl, disabled=["Description", "Qty", "Unit price (ex-GST)"],
                                                 width="stretch", key="post_" + d["file"])
                            st.caption("Check the 'Stock item' names. Type an existing item's name to add to it, or keep the new name. "
                                       "Nothing changes until you confirm.")
                            if st.button("Confirm and add to stock", key="btn_" + d["file"], disabled=has_err):
                                pairs = [(l, n) for l, n, add in zip(goods, edt["Stock item"], edt["Add"]) if add and str(n).strip()]
                                store.post_invoice(d, pairs)
                                tasks.complete_by_ref("invoice", f"review:{d['supplier_gstin']}|{d['number']}")
                                st.success(f"Added {len(pairs)} items to stock.")
                                st.rerun()
                        else:
                            po_no = pick.split(" ")[0]
                            po_items = purchasing.po_lines(po_no)["item"].tolist()
                            tbl = pd.DataFrame({"Description": [l["description"][:60] for l in goods], "Qty": [l["qty"] for l in goods],
                                                "Unit price (ex-GST)": [l["rate"] for l in goods],
                                                "PO item": [purchasing.suggest_po_item(l, po_items) or "(not on PO)" for l in goods]})
                            edt = st.data_editor(tbl, disabled=["Description", "Qty", "Unit price (ex-GST)"], width="stretch", key="m_" + d["file"],
                                                 column_config={"PO item": st.column_config.SelectboxColumn(options=po_items + ["(not on PO)"], required=True)})
                            mapping = [(l, None if p == "(not on PO)" else p) for l, p in zip(goods, edt["PO item"])]
                            mdf, mchecks = purchasing.three_way_match(po_no, mapping, d)
                            st.markdown(f"**Three-way match against {po_no}**")
                            st.dataframe(mdf, width="stretch")
                            for lv, msg in mchecks:
                                st.markdown(f"{ICON[lv]} {msg}")
                            blocked = has_err or any(lv == "error" for lv, _ in mchecks)
                            if any(lv == "error" for lv, _ in mchecks):
                                tasks.add_task(f"Resolve mismatch between invoice {d['number']} and {po_no} with {d['supplier']}",
                                               datetime.date.today() + datetime.timedelta(days=2), "high", source="procurement",
                                               source_ref=f"mismatch:{po_no}:{d['number']}")
                            st.caption("Stock comes from the goods receipt, so this does not add stock again.")
                            if st.button("Record invoice against this PO", key="pbtn_" + d["file"], disabled=blocked):
                                store.post_invoice(d, [(l, p) for l, p in mapping if p], add_stock=False)
                                purchasing.link_invoice(po_no, d)
                                tasks.complete_by_ref("invoice", f"review:{d['supplier_gstin']}|{d['number']}")
                                tasks.complete_by_ref("procurement", f"mismatch:{po_no}:{d['number']}")
                                st.success("Invoice recorded against the purchase order.")
                                st.rerun()

with tab6:
    st.write("Upload PCB BOM exports from EasyEDA (CSV). Stock and price are blank in these files, so enter them below.")
    bfiles = st.file_uploader("BOM CSV files", type="csv", accept_multiple_files=True, key="bom")
    if bfiles:
        frames = []
        for f in bfiles:
            df = pcb.flag_issues(pcb.load_bom(f.getvalue()))
            boards = st.number_input(f"Boards to build: {f.name}", 1, 10000, 10, key="n_" + f.name)
            st.dataframe(df.drop(columns=["ID"]), width="stretch")
            st.caption(f"{int((df['Issues'] != '').sum())} of {len(df)} lines have data issues "
                       f"({int(df['Price'].isna().sum())} without price).")
            n_np = int(df["Price"].isna().sum())
            if n_np:
                tasks.add_task(f"Get prices for {n_np} parts on {f.name}", datetime.date.today() + datetime.timedelta(days=7),
                               "medium", source="bom", source_ref=f"noprice:{f.name}")
            df["required"] = df["Quantity"] * boards
            frames.append(df)
        allb = pd.concat(frames)
        req = allb.groupby(["Name", "Manufacturer Part", "Supplier"], dropna=False, as_index=False).agg(required=("required", "sum"))
        cost = store.cost_bom(req)
        st.subheader("Vendors and cost")
        st.caption("Vendor and price come from invoices you added to stock when the part matches a stock item. "
                   "Otherwise the vendor listed in the BOM is shown; enter a price and save it to reuse it.")
        ed = st.data_editor(cost, disabled=[c for c in cost.columns if c not in ("Vendor", "Unit price")],
                            column_order=[c for c in cost.columns if c != "key"], width="stretch", key="bom_cost")
        price = ed["Unit price"].fillna(0)
        ed["Shortage"] = (ed["required"] - ed["In stock"]).clip(lower=0)
        m1, m2, m3 = st.columns(3)
        m1.metric("Full BOM cost (priced lines)", f"₹{(ed['required'] * price).sum():,.0f}")
        m2.metric("Cost of what is still to buy", f"₹{(ed['Shortage'] * price).sum():,.0f}")
        m3.metric("Lines without a price", int(ed["Unit price"].isna().sum()))
        if st.button("Save entered prices"):
            n = 0
            for _, r in ed[ed["Unit price"].notna() & (ed["Source"] != "Purchase invoice")].iterrows():
                store.save_price(r["key"], r["Vendor"], r["Unit price"])
                n += 1
            st.success(f"Saved {n} prices.")
        st.download_button("Download costed BOM (CSV)", ed.drop(columns=["key"]).to_csv(index=False), "costed_bom.csv")

with tab7:
    st.subheader("Current stock")
    st.dataframe(store.stock(), width="stretch")
    st.subheader("Add or correct stock manually (opening balances, usage, damage)")
    c1, c2, c3 = st.columns([3, 1, 3])
    nm, qt, nt = c1.text_input("Item name"), c2.number_input("Qty (+/-)", value=0.0), c3.text_input("Note", "opening balance")
    if st.button("Record adjustment") and nm.strip() and qt != 0:
        store.adjust(nm, qt, nt)
        st.rerun()
    st.subheader("Ledger (every change, newest first)")
    st.dataframe(store.ledger(), width="stretch")

with tab8:
    st.subheader("Morning briefing")
    st.markdown(tasks.briefing_text())
    b = tasks.briefing()
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Overdue", len(b["overdue"]))
    m2.metric("Due today", len(b["today"]))
    m3.metric("Next 7 days", len(b["week"]))
    m4.metric("Open tasks", b["open"])
    st.subheader("Add a task")
    with st.form("new_task", clear_on_submit=True):
        c1, c2, c3, c4 = st.columns([4, 2, 2, 2])
        t_title, t_due = c1.text_input("Task"), c2.date_input("Due date", value=None)
        t_pr, t_owner = c3.selectbox("Priority", ["high", "medium", "low"], index=1), c4.text_input("Owner")
        if st.form_submit_button("Add task") and t_title.strip():
            tasks.add_task(t_title.strip(), t_due, t_pr, t_owner)
            st.rerun()
    st.subheader("Open tasks (tick Done to complete)")
    tdf = tasks.list_tasks("open")
    if tdf.empty:
        st.info("No open tasks. Upload an invoice or BOM and the agents will raise tasks.")
    else:
        today = str(datetime.date.today())
        view = tdf[["id", "title", "due", "priority", "owner", "est_hours", "blocked_by", "stage", "source"]].copy()
        view.insert(0, "Done", False)
        view.insert(3, "When", ["Overdue" if (d and d < today) else ("Today" if d == today else "") for d in view["due"]])
        ed_t = st.data_editor(view, disabled=[c for c in view.columns if c not in ("Done", "est_hours")], hide_index=True, width="stretch", key="todo",
                              column_config={"est_hours": st.column_config.NumberColumn("Hours", min_value=0.0, step=0.5), "blocked_by": "Waiting for"})
        chg = [(r.id, r.est_hours) for r, o in zip(ed_t.itertuples(), view.itertuples())
               if not (pd.isna(r.est_hours) and pd.isna(o.est_hours)) and r.est_hours != o.est_hours]
        for tid, h in chg:
            tasks.set_hours(tid, h)
        blocked_ids = set(view.loc[view["blocked_by"] != "", "id"])
        done_ids = ed_t.loc[ed_t["Done"], "id"].tolist()
        deleg_ids = set(view.loc[view["stage"] != "new", "id"])
        ok_ids = [i for i in done_ids if i not in blocked_ids and i not in deleg_ids]
        if len(ok_ids) < len(done_ids):
            st.warning("Some ticked tasks are waiting for other tasks, or are delegated (they are closed by their reviewer in tab 14), so they were not completed.")
        for i in ok_ids:
            tasks.complete_task(i)
        if ok_ids or chg:
            st.rerun()
        if len(tdf) > 1:
            with st.expander("Make a task wait for another task"):
                opts = {int(i): f"#{i} {t[:50]}" for i, t in zip(tdf["id"], tdf["title"])}
                c1, c2 = st.columns(2)
                dep_a = c1.selectbox("This task", list(opts), format_func=opts.get, key="dep_a")
                dep_b = c2.selectbox("cannot finish until this one is done", list(opts), format_func=opts.get, index=1, key="dep_b")
                if st.button("Add dependency", key="dep_add"):
                    try:
                        tasks.add_dependency(dep_a, dep_b)
                        st.rerun()
                    except ValueError as e:
                        st.error(str(e))
    st.subheader("Appointments")
    with st.form("new_event", clear_on_submit=True):
        e1, e2, e3, e4, e5 = st.columns([4, 2, 2, 2, 3])
        ev_t, ev_d = e1.text_input("Appointment"), e2.date_input("Date", value=datetime.date.today())
        ev_s, ev_m = e3.time_input("Start", datetime.time(10, 0)), e4.number_input("Minutes", 15, 480, 60, step=15)
        ev_l = e5.text_input("Location")
        if st.form_submit_button("Add appointment") and ev_t.strip():
            s = datetime.datetime.combine(ev_d, ev_s)
            tasks.add_event(ev_t.strip(), s, s + datetime.timedelta(minutes=int(ev_m)), ev_l)
            st.rerun()
    st.dataframe(tasks.list_events(60), width="stretch")
    st.download_button("Download calendar (.ics) for Google Calendar / Outlook", tasks.to_ics(), "botics_calendar.ics", "text/calendar")
    with st.expander("Completed tasks"):
        st.dataframe(tasks.list_tasks("done"), width="stretch")

with tab9:
    st.subheader("Create a purchase order")
    c1, c2, c3 = st.columns([3, 3, 2])
    v_name, v_gst = c1.text_input("Vendor", key="po_vendor"), c2.text_input("Vendor GSTIN (optional)", key="po_gstin")
    v_exp = c3.date_input("Expected delivery", datetime.date.today() + datetime.timedelta(days=7), key="po_exp")
    po_df = st.data_editor(pd.DataFrame({"item": [""], "qty": [1.0], "unit_price": [0.0]}), num_rows="dynamic",
                           width="stretch", key="po_new_lines")
    st.caption("Unit price excludes GST. Purchase value decides who must approve: " +
               ", ".join(f"up to ₹{l:,.0f}: {r}" if l != float("inf") else f"above: {r}" for l, r in purchasing.LIMITS))
    if st.button("Create purchase order"):
        try:
            st.success(f"Created {purchasing.create_po(v_name, list(po_df[['item', 'qty', 'unit_price']].itertuples(index=False, name=None)), v_gst, v_exp)} (pending approval)")
        except ValueError as e:
            st.error(str(e))
    st.subheader("Purchase orders")
    ptab = purchasing.po_table()
    st.dataframe(ptab, width="stretch")
    if len(ptab):
        sel = st.selectbox("Open a purchase order", ptab["po_no"], key="po_sel")
        row, lines = ptab[ptab["po_no"] == sel].iloc[0], purchasing.po_lines(sel)
        st.dataframe(lines.drop(columns=["line_id"]), width="stretch")
        if row["status"] == "pending_approval":
            st.info(f"Value ₹{row['total']:,.0f} needs approval from: **{row['approver_role']}**. Nothing is ordered until approved.")
            who = st.text_input("Approver name", key="approver")
            b1, b2, _ = st.columns([1, 1, 4])
            for label, ok, col in (("Approve", True, b1), ("Reject", False, b2)):
                if col.button(label, key=f"po_{label.lower()}"):
                    try:
                        purchasing.decide_po(sel, ok, who)
                        st.rerun()
                    except ValueError as e:
                        st.error(str(e))
        elif row["status"] in ("approved", "partially_received"):
            st.markdown(f"Approved by **{row['approved_by']}**. Record what actually arrived (stock gets received minus rejected).")
            rec = lines[["line_id", "item", "remaining"]].copy()
            rec["receive_now"], rec["rejected"], rec["note"] = rec["remaining"], 0.0, ""
            red = st.data_editor(rec, disabled=["line_id", "item", "remaining"], hide_index=True, width="stretch", key="grn_editor")
            if st.button("Record goods receipt", key="po_receive"):
                try:
                    g = purchasing.receive(sel, list(red[["line_id", "receive_now", "rejected", "note"]].itertuples(index=False, name=None)))
                    st.success(f"Recorded {g}; stock updated.")
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))
        else:
            st.info(f"Status: {row['status'].replace('_', ' ')}")
        hist = purchasing.grn_history(sel)
        if len(hist):
            st.markdown("**Goods receipts**")
            st.dataframe(hist, width="stretch")


# ===================== CEO assistant screens =====================
with tab0:
    eb = ceo.executive_briefing()
    k = st.columns(6)
    k[0].metric("Open tasks", eb["tasks"]["open"])
    k[1].metric("Overdue tasks", len(eb["tasks"]["overdue"]))
    k[2].metric("Pending approvals", len(eb["approvals"]))
    k[3].metric("Payments due (7d)", f"₹{eb['payments']['due7']:,.0f}")
    k[4].metric("Compliance (30d)", len(eb["compliance"]))
    k[5].metric("Projects at risk", int(eb["portfolio"]["status"].isin(["Delayed", "At risk"]).sum()) if len(eb["portfolio"]) else 0)
    st.markdown(ceo.briefing_markdown(eb))
    nt = notify.recent(6)
    if len(nt):
        with st.expander(f"Notifications ({len(nt)} latest)"):
            for r in nt.itertuples():
                st.markdown(f"- **{r.level}** · {r.title}")
    st.subheader("Assistant")
    llm_on = assistant.get_llm() is not None
    st.caption(f"Mode: {'AI assistant (' + ai.PROVIDER + ')' if llm_on else 'keyword commands only (no AI model configured, see README)'}. "
               "It can look things up and prepare work, but it cannot approve anything.")
    st.session_state.setdefault("chat", [])
    st.session_state.setdefault("agent_msgs", [])
    for m in st.session_state["chat"]:
        with st.chat_message(m["role"]):
            st.markdown(m["text"])
            if m.get("tools"):
                st.caption("Used: " + ", ".join(m["tools"]))
    prompt = st.chat_input("Ask or tell the assistant, e.g. what needs my attention today?", key="chat_in")
    if prompt:
        reply, trace = assistant.chat(prompt, st.session_state["agent_msgs"])
        st.session_state["chat"] += [{"role": "user", "text": prompt}, {"role": "assistant", "text": reply, "tools": [t[0] for t in trace]}]
        st.rerun()
    st.subheader("Approval centre")
    st.caption("Everything waiting for a decision, from every agent. Approving a purchase order here is the same as in tab 9.")
    who = st.text_input("Approving as (your name)", key="ap_who")
    ap = eb["approvals"]
    pa = assistant.pending_actions()
    for r in pa.itertuples():
        c1, c3, c4 = st.columns([8, 1, 1])
        c1.markdown(f"**Assistant request #{r.id}** · {r.tool.replace('_', ' ')}  \n`{r.args}`")
        for label, ok, col in (("Approve", True, c3), ("Reject", False, c4)):
            if col.button(label, key=f"aa_{label}_{r.id}"):
                try:
                    assistant.decide_action(r.id, ok, who)
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))
    if ap.empty and pa.empty:
        st.info("Nothing is waiting for approval.")
    for r in ap.itertuples():
        c1, c2, c3, c4 = st.columns([6, 2, 1, 1])
        c1.markdown(f"**{r.kind}** · {r.title}  \n{r.ref} · {r.dept} · needs **{r.approver}**")
        c2.markdown(f"₹{r.amount:,.0f}" if r.kind != "Task review" else "")
        for label, ok, col in (("Approve", True, c3), ("Reject", False, c4)):
            if col.button(label, key=f"ap_{label}_{r.kind}_{r.ref}"):
                try:
                    ceo.decide(r.kind, r.ref, ok, who)
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))

with tab10:
    st.subheader("Project portfolio")
    pf = ceo.portfolio()
    if len(pf):
        st.dataframe(pf, width="stretch")
    with st.expander("Create a project", expanded=pf.empty):
        c1, c2, c3 = st.columns([4, 2, 2])
        pn, po_, pb = c1.text_input("Project name", key="pj_name"), c2.text_input("Project owner", key="pj_owner"), c3.number_input("Budget (₹)", 0.0, step=10000.0, key="pj_budget")
        c1, c2, c3, c4 = st.columns(4)
        ps_, pe_ = c1.date_input("Start", datetime.date.today(), key="pj_start"), c2.date_input("End", datetime.date.today() + datetime.timedelta(days=56), key="pj_end")
        pp_ = c3.selectbox("Product (for material check)", ["(none)"] + sorted(bom["product_id"].unique()), key="pj_prod")
        pq_ = c4.number_input("Units to build", 0, 100000, 0, key="pj_qty")
        if st.button("Create project", key="pj_create") and pn.strip():
            st.success(f"Created {ceo.create_project(pn.strip(), po_, ps_, pe_, pb, '' if pp_ == '(none)' else pp_, pq_)}")
            st.rerun()
    if len(pf):
        code = st.selectbox("Open a project", pf["code"], format_func=lambda c: f"{c} · {pf.set_index('code').loc[c, 'name']}", key="pj_sel")
        prow, ps = pf.set_index("code").loc[code], ceo.project_status(code)
        m = st.columns(4)
        m[0].metric("Status", ps["status"])
        m[1].metric("Actual progress", f"{ps['progress']}%")
        m[2].metric("Planned by today", f"{ps['planned']}%")
        m[3].metric("Overdue items", ps["overdue"])
        items = ceo.project_items(code)
        if len(items):
            edited = st.data_editor(items, hide_index=True, width="stretch", key=f"items_{code}", disabled=["id", "title", "kind", "start"],
                                    column_config={"progress": st.column_config.NumberColumn(min_value=0, max_value=100, step=5)})
            if st.button("Save progress", key=f"save_{code}"):
                ceo.update_items(edited)
                st.rerun()
            import altair as alt
            g = items.assign(start=pd.to_datetime(items["start"]), end=pd.to_datetime(items["end"]) + pd.Timedelta(days=1))
            bars = alt.Chart(g).mark_bar().encode(x=alt.X("start:T", title=None), x2="end:T", y=alt.Y("title:N", sort=None, title=None),
                                                   color=alt.Color("kind:N", title=None), tooltip=["title", "owner", "progress"])
            rule = alt.Chart(pd.DataFrame({"today": [pd.Timestamp(datetime.date.today())]})).mark_rule(color="red").encode(x="today:T")
            st.altair_chart(bars + rule, width="stretch")
        with st.form(f"item_form_{code}", clear_on_submit=True):
            c1, c2, c3, c4, c5 = st.columns([4, 2, 2, 2, 2])
            it_t, it_k = c1.text_input("Milestone or task"), c2.selectbox("Type", ["task", "milestone"])
            it_s, it_e = c3.date_input("Start", datetime.date.today()), c4.date_input("End", datetime.date.today() + datetime.timedelta(days=7))
            it_o = c5.text_input("Owner")
            if st.form_submit_button("Add to project") and it_t.strip():
                ceo.add_item(code, it_t.strip(), it_k, it_s, it_e, it_o)
                st.rerun()
        if prow["product_id"] and prow["quantity"]:
            with st.expander(f"Material check: {int(prow['quantity'])} x {prow['product_id']} (sample robot kit BOM)"):
                sh = inv.calculate_shortage(components, bom, prow["product_id"], int(prow["quantity"]))
                st.dataframe(sh[sh["shortage"] > 0], width="stretch")
                if st.button("Add procurement task for the shortages", key=f"mat_{code}") and (sh["shortage"] > 0).any():
                    tasks.add_task(f"[{code}] Procure {int((sh['shortage'] > 0).sum())} short components for {int(prow['quantity'])} units",
                                   datetime.date.today() + datetime.timedelta(days=2), "high", source="project", source_ref=f"{code}:materials")
                    st.success("Task added.")

with tab11:
    st.subheader("Minutes of meeting")
    sample = ("Title: New Educational Robot Development Review\nDate: " + str(datetime.date.today()) +
              "\nObjective: Review development and manufacturing readiness of the new robot kit\nDecisions:\n- Use ESP32-S3 as the main controller\n"
              "- Manufacture 100 units in the first batch\n- Complete prototype testing before releasing the production BOM\nAction items:\n"
              "- Finalise PCB schematic | R&D Engineer | " + (datetime.date.today() + datetime.timedelta(days=3)).strftime("%d %b") +
              "\n- Prepare production BOM | Technical Team | " + (datetime.date.today() + datetime.timedelta(days=4)).strftime("%d %b") +
              "\n- Obtain supplier quotations | Purchase Team | " + (datetime.date.today() + datetime.timedelta(days=7)).strftime("%d %b") +
              "\nNext review: " + (datetime.date.today() + datetime.timedelta(days=14)).strftime("%d %b"))
    st.caption("Write minutes in this format (or paste rough notes and use the AI button if an AI model is configured). Sample shown.")
    txt = st.text_area("Meeting notes", sample, height=260, key="mom_text")
    if ai.ai_available() and st.button("Structure rough notes with AI", key="mom_ai"):
        st.session_state["mom_text"] = ai.extract_minutes(txt) or txt
        st.rerun()
    pm = ceo.parse_minutes(txt)
    st.markdown(f"**{pm['title'] or 'Untitled meeting'}** · {pm['date'] or 'no date'} · {len(pm['decisions'])} decision(s) · {len(pm['actions'])} action item(s)")
    if pm["actions"]:
        drafts = pd.DataFrame([{"Create": True, "task": x["task"], "owner": x["owner"], "due": x["due"]} for x in pm["actions"]])
        dr = st.data_editor(drafts, hide_index=True, width="stretch", key=f"mom_actions_{abs(hash(txt)) % 10**6}",
                            column_config={"due": st.column_config.DateColumn()})
    if st.button("Confirm: save minutes, decisions and create tasks", key="mom_save") and (pm["decisions"] or pm["actions"]):
        mno = ceo.save_mom(pm)
        n = ceo.create_action_tasks(mno, [{"task": r.task, "owner": r.owner, "due": r.due if pd.notna(r.due) else None} for r in dr.itertuples() if r.Create]) if pm["actions"] else 0
        st.success(f"Saved {mno}; created {n} task(s). Assign and track them in tab 8.")
    st.subheader("Decision register")
    with st.form("dec_form", clear_on_submit=True):
        c1, c2, c3, c4 = st.columns([4, 3, 2, 2])
        dd, dc, do_ = c1.text_input("Decision"), c2.text_input("Why / context"), c3.text_input("Owner")
        dr_ = c4.date_input("Review on", value=None)
        if st.form_submit_button("Record decision") and dd.strip():
            ceo.add_decision(dd.strip(), dc, do_, dr_)
            st.rerun()
    st.dataframe(ceo.decisions(), width="stretch")
    with st.expander("Meeting archive"):
        st.dataframe(ceo.moms(), width="stretch")

with tab12:
    st.subheader("Compliance register")
    st.caption("Due dates must come from your CA or an official notice. A reminder plan (30, 15, 7, 3 and 1 days before) is only created for a verified date.")
    cd = ceo.compliance_df()
    if cd.empty and st.button("Load starter checklist from the blueprint (no dates, all 'under review')", key="comp_seed"):
        ceo.load_starter()
        st.rerun()
    if len(cd):
        st.dataframe(cd, width="stretch")
    with st.expander("Add or update a compliance item"):
        c1, c2, c3 = st.columns(3)
        cn, cau, cfr = c1.text_input("Name", key="c_name"), c2.text_input("Authority", key="c_auth"), c3.text_input("Frequency", key="c_freq")
        c1, c2, c3, c4 = st.columns(4)
        cdu = c1.date_input("Due date", value=None, key="c_due")
        cow, cag = c2.text_input("Internal owner", key="c_owner"), c3.text_input("CA / agency", key="c_agency")
        cve = c4.text_input("Date verified by (name or source)", key="c_ver")
        cap = st.selectbox("Applicability", ["applicable", "under review", "not applicable"], key="c_app")
        if st.button("Save compliance item", key="c_save") and cn.strip():
            ceo.add_compliance(cn.strip(), cau, cfr, cdu, cow, cag, cve, cap)
            st.rerun()
    open_c = cd[cd["status"] == "open"] if len(cd) else cd
    if len(open_c):
        with st.expander("Mark a compliance item complete (needs proof)"):
            cid = st.selectbox("Item", open_c["id"], format_func=lambda i: open_c.set_index("id").loc[i, "name"], key="c_done_sel")
            ack = st.text_input("Filing acknowledgement number / proof reference", key="c_ack")
            if st.button("Mark complete", key="c_done"):
                try:
                    ceo.complete_compliance(cid, ack)
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))
    st.subheader("Payments and financial commitments")
    s = ceo.payments_summary()
    m = st.columns(3)
    m[0].metric("Due within 7 days", f"₹{s['due7']:,.0f}")
    m[1].metric("Due within 30 days", f"₹{s['due30']:,.0f}")
    m[2].metric("Overdue", f"₹{s['overdue']:,.0f}", f"{s['overdue_n']} payment(s)" if s["overdue_n"] else None, delta_color="inverse")
    c1, c2, c3, c4, c5 = st.columns([3, 2, 2, 2, 3])
    pay_to, pay_cat = c1.text_input("Payee", key="pay_to"), c2.selectbox("Category", ["Supplier", "Salary", "Rent", "Statutory", "Professional fees", "Subscription", "Other"], key="pay_cat")
    pay_amt, pay_due = c3.number_input("Amount (₹)", 0.0, step=1000.0, key="pay_amt"), c4.date_input("Due", datetime.date.today() + datetime.timedelta(days=7), key="pay_due")
    pay_note = c5.text_input("Note / invoice ref", key="pay_note")
    if st.button("Schedule payment", key="pay_add"):
        try:
            ceo.add_payment(pay_to, pay_cat, pay_amt, pay_due, note=pay_note)
            st.rerun()
        except ValueError as e:
            st.error(str(e))
    pays = ceo.payments_df()
    st.dataframe(pays, width="stretch")
    appr = pays[pays["status"] == "approved"]
    if len(appr):
        c1, c2, c3 = st.columns([4, 4, 1])
        pid = c1.selectbox("Mark as paid", appr["id"], format_func=lambda i: f"#{i} {appr.set_index('id').loc[i, 'payee']} ₹{appr.set_index('id').loc[i, 'amount']:,.0f}", key="pay_sel")
        pref = c2.text_input("Bank / UPI reference", key="pay_ref")
        if c3.button("Paid", key="pay_paid"):
            try:
                ceo.mark_paid(pid, pref)
                st.rerun()
            except ValueError as e:
                st.error(str(e))
    st.caption("Payments need approval in the CEO Home approval centre. This demo never moves money; changes to bank details must be verified independently.")

with tab13:
    st.subheader("Weekly management report")
    rep = reports.weekly_report()
    st.markdown(rep)
    st.download_button("Download report (.md)", rep, f"weekly_report_{datetime.date.today()}.md", key="rep_dl")
    st.caption("A copy is also written every Friday by the scheduler (see README).")
    st.subheader("Workload")
    cap = st.number_input("Weekly capacity per person (hours)", 5.0, 80.0, 40.0, step=5.0, key="cap")
    st.dataframe(tasks.workload(capacity=cap), width="stretch")
    st.caption("Counts overdue tasks and tasks due in the next 7 days. Set hours per task in tab 8. This shows how much is planned, not how well anyone performs.")
    st.subheader("Renewals and subscriptions")
    c1, c2, c3, c4, c5 = st.columns([4, 2, 2, 2, 2])
    rn, rc = c1.text_input("What is being renewed", key="ren_name"), c2.selectbox("Type", ["Domain", "Hosting", "Software", "Insurance", "Lease", "Licence", "Contract", "Other"], key="ren_cat")
    ra, rd = c3.number_input("Amount (₹)", 0.0, step=500.0, key="ren_amt"), c4.date_input("Due date", datetime.date.today() + datetime.timedelta(days=30), key="ren_due")
    ro = c5.text_input("Owner", key="ren_owner")
    if st.button("Add renewal", key="ren_add"):
        try:
            ceo.add_renewal(rn, rc, ra, rd, ro)
            st.rerun()
        except ValueError as e:
            st.error(str(e))
    rdf = ceo.renewals_df()
    st.dataframe(rdf, width="stretch")
    if len(rdf):
        c1, c2, c3 = st.columns([4, 2, 2])
        rsel = c1.selectbox("Mark as renewed", rdf["id"], format_func=lambda i: rdf.set_index("id").loc[i, "name"], key="ren_sel")
        rnew = c2.date_input("Next due date", datetime.date.today() + datetime.timedelta(days=365), key="ren_new")
        if c3.button("Renewed", key="ren_done"):
            ceo.renew(rsel, rnew)
            st.rerun()

with tab14:
    st.subheader("Team tasks")
    st.caption("Assign work, follow acknowledgement and progress, and review what is delivered. A task is closed only when its reviewer approves it. "
               "There are no individual logins yet, so type your own name; it must match the assignee or reviewer.")
    if "flash" in st.session_state:
        msg, warn = st.session_state.pop("flash")
        st.success(msg)
        if warn:
            st.warning(warn)
    dl, cnt = delegation.delegated(), delegation.stage_counts()
    m = st.columns(6)
    for col, (k, lab) in zip(m, [("assigned", "Assigned"), ("acknowledged", "Acknowledged"), ("in_progress", "In progress"), ("submitted", "Waiting for review"),
                                  ("reopened", "Reopened"), ("on_hold", "On hold")]):
        col.metric(lab, cnt[k])
    with st.expander("Assign a new task", expanded=dl.empty):
        c1, c2, c3 = st.columns([4, 2, 2])
        a_t, a_who, a_by = c1.text_input("Task", key="dt_title"), c2.text_input("Assign to", key="dt_who"), c3.text_input("Assigned by", key="dt_by")
        c1, c2, c3, c4 = st.columns(4)
        a_rev, a_due = c1.text_input("Reviewer (defaults to assigned by)", key="dt_rev"), c2.date_input("Due", value=None, key="dt_due")
        a_hrs, a_pr = c3.number_input("Estimated hours", 0.0, step=0.5, key="dt_hrs"), c4.selectbox("Priority", ["high", "medium", "low"], index=1, key="dt_pr")
        a_acc = st.text_area("What must be delivered (acceptance criteria)", key="dt_acc", height=70)
        if st.button("Assign task", key="dt_assign"):
            try:
                tid, warn = delegation.create_and_assign(a_t, a_who, a_by, a_due, a_rev, a_hrs or None, a_acc, a_pr)
                st.session_state["flash"] = (f"Task #{tid} assigned to {a_who.strip()}. They must acknowledge it.", warn)
                st.rerun()
            except ValueError as e:
                st.error(str(e))
    if dl.empty:
        st.info("No delegated tasks yet.")
    else:
        show = dl[["id", "title", "owner", "reviewer", "stage", "due", "progress", "est_hours", "actual_hours"]].copy()
        show["stage"] = show["stage"].map(delegation.LABEL)
        st.dataframe(show, hide_index=True, width="stretch")
        sel = st.selectbox("Open a task", dl["id"], format_func=lambda i: f"#{i} {dl.set_index('id').loc[i, 'title'][:60]} ({delegation.LABEL[dl.set_index('id').loc[i, 'stage']]})", key="dt_sel")
        row = dl.set_index("id").loc[sel]
        st.markdown(f"**{row['title']}**  \nAssigned to **{row['owner']}**, reviewer **{row['reviewer']}**, stage **{delegation.LABEL[row['stage']]}**"
                    + (f"  \nDeliver: {row['acceptance']}" if row["acceptance"] else ""))
        actor = st.text_input("Acting as (your name)", key="dt_actor")

        def act(fn, msg, *args):
            try:
                fn(*args)
                st.session_state["flash"] = (msg, "")
                st.rerun()
            except ValueError as e:
                st.error(str(e))
        stg = row["stage"]
        if stg == "assigned":
            if st.button("Acknowledge", key="dt_ack"):
                act(delegation.acknowledge, "Acknowledged.", sel, actor)
        if stg in delegation.WORKING:
            c1, c2, c3 = st.columns([1, 1, 4])
            pr = c1.number_input("Progress %", 0, 100, int(row["progress"]), key="dt_prog")
            hr = c2.number_input("Hours spent", 0.0, step=0.5, key="dt_hours")
            nt = c3.text_input("Note", key="dt_note")
            if st.button("Update progress", key="dt_upd"):
                act(delegation.update_progress, "Progress updated.", sel, actor, pr, nt, hr)
            dv = st.text_input("Deliverable (file name, link or description)", key="dt_deliv")
            if st.button("Submit for review", key="dt_submit"):
                act(delegation.submit, "Submitted. The reviewer has been notified.", sel, actor, dv)
        if stg == "submitted":
            rn = st.text_input("Review note (required to reopen)", key="dt_rnote")
            b1, b2, _ = st.columns([1, 1, 4])
            if b1.button("Approve and close", key="dt_approve"):
                act(delegation.review, "Approved and closed.", sel, actor, True, rn)
            if b2.button("Reopen", key="dt_reopen"):
                act(delegation.review, "Reopened with your note.", sel, actor, False, rn)
        with st.expander("Hold, resume, reassign, cancel or comment"):
            why = st.text_input("Reason or comment", key="dt_why")
            b = st.columns(5)
            if stg == "on_hold":
                if b[0].button("Resume", key="dt_resume"):
                    act(delegation.resume, "Resumed.", sel, actor)
            elif b[0].button("Put on hold", key="dt_hold"):
                act(delegation.hold, "Put on hold.", sel, actor, why)
            newp = b[1].text_input("Reassign to", key="dt_newp", label_visibility="collapsed", placeholder="Reassign to…")
            if b[2].button("Reassign", key="dt_reassign"):
                act(delegation.reassign, "Reassigned; the new person must acknowledge.", sel, newp, actor, why)
            if b[3].button("Cancel task", key="dt_cancel"):
                act(delegation.cancel, "Cancelled.", sel, actor, why)
            if b[4].button("Add comment", key="dt_comment"):
                act(delegation.comment, "Comment added.", sel, actor, why)
        st.markdown("**History**")
        st.dataframe(delegation.history(sel), hide_index=True, width="stretch")
    st.subheader("Delegated work by employee")
    st.dataframe(delegation.employee_report(), hide_index=True, width="stretch")
    st.caption("This shows how work is flowing, not a rating of anyone's performance.")
