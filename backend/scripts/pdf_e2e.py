import asyncio, base64, io, json, sys, time, uuid
import httpx, websockets

BASE = "http://127.0.0.1:3081"

def make_pdf(text):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    w = PdfWriter(); page = w.add_blank_page(width=300, height=300)
    c = DecodedStreamObject()
    c.set_data(f"BT /F1 14 Tf ({text}) Tj ET".encode("latin-1"))
    page[NameObject("/Contents")] = c
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    buf = io.BytesIO(); w.write(buf); return buf.getvalue()

async def main():
    magic = f"ZEBRACOV-{uuid.uuid4().hex[:8].upper()}"
    pdf = make_pdf(f"CONFIDENTIAL codeword {magic} embedded here")
    TOKEN = sys.argv[1]
    cookie = f"octave_session={TOKEN}"
    async with httpx.AsyncClient(base_url=BASE, timeout=30, headers={"Cookie": cookie}, trust_env=False) as c:
        r = await c.post("/api/sessions", json={"title": f"pdf-e2e {int(time.time())}"})
        assert r.status_code in (200, 201), r.text[:200]
        sid = r.json()["id"]

    async with websockets.connect(f"ws://127.0.0.1:3081/ws", additional_headers={"Cookie": cookie}) as ws:
        await ws.send(json.dumps({"type": "join", "session_id": sid}))
        joined = json.loads(await asyncio.wait_for(ws.recv(), 10))
        assert joined["type"] == "joined", joined
        await ws.send(json.dumps({
            "type": "user_message", "session_id": sid,
            "content": "Reply with ONLY the codeword from my attached PDF.",
            "files": [{"name": "e2e-secret.pdf", "mimeType": "application/pdf",
                       "data": base64.b64encode(pdf).decode()}],
        }))
        reply, t0 = "", time.time()
        while time.time() - t0 < 100:
            try:
                raw = await asyncio.wait_for(ws.recv(), 100)
            except asyncio.TimeoutError:
                break
            f = json.loads(raw)
            print("frame:", f.get("type"), str(f)[:110])
            if f.get("type") == "pi_event":
                ev = f.get("event") or {}
                if ev.get("t") in ("text", "delta"):
                    reply += ev.get("data") or ""
            if reply and f.get("type") == "pi_event" and (f.get("event") or {}).get("t") in ("end", "turn_end", "done", "settled"):
                await asyncio.sleep(0.5)
                break
            if f.get("type") in ("stream_end", "agent_state", "turn_complete", "round_end") and reply:
                await asyncio.sleep(1.0)
                break
            if f.get("type") == "error":
                print("WS ERROR:", f); break
    print("reply tail:", reply[-120:].replace("\n", " "))
    ok = magic in reply
    async with httpx.AsyncClient(base_url=BASE, timeout=30, headers={"Cookie": cookie}, trust_env=False) as c:
        r = await c.get(f"/api/sessions/{sid}/files")
        ledger = [(f["filename"], f["mime"], f["source"]) for f in r.json()]
    print("ledger:", ledger)
    ledger_ok = any(fn == "e2e-secret.pdf" and mm == "application/pdf" for fn, mm, _ in ledger)
    print(f"\nMODEL READ PDF: {ok} | LEDGER MIRRORED: {ledger_ok}")
    sys.exit(0 if (ok and ledger_ok) else 1)

asyncio.run(main())
