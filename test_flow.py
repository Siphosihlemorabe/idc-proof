"""End-to-end check: register, run a session, collect signatures from a
second 'device', upload a photo, write the description, export the PDF."""
import io
import json
import math
import re
import sys
from pathlib import Path

from PIL import Image
from fastapi.testclient import TestClient

from app.main import app
from app.routers.sessions import reaches_off_network


def handwriting(seed: float, points: int = 90):
    """Fake a signature: a wobbly cursive-ish path across the pad."""
    stroke = []
    for i in range(points):
        t = i / points
        x = 20 + t * 240
        y = 95 + math.sin(t * 9 + seed) * 26 + math.sin(t * 31 + seed) * 5
        stroke.append([round(x, 1), round(y, 1), i * 12])
    tail = [[round(200 + i * 3.5, 1), round(70 + math.sin(i * 0.8) * 14, 1), 1200 + i * 15]
            for i in range(20)]
    return json.dumps([stroke, tail])


def fake_photo():
    img = Image.new("RGB", (900, 600), (222, 226, 240))
    for x in range(0, 900, 60):
        for y in range(0, 600, 60):
            if (x // 60 + y // 60) % 2 == 0:
                img.paste((198, 204, 226), (x, y, x + 60, y + 60))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def main():
    client = TestClient(app)
    ok = lambda label, cond: print(f"  {'PASS' if cond else 'FAIL'}  {label}") or cond

    results = []

    # --- register -----------------------------------------------------
    r = client.post("/register", data={
        "name": "Sim Nkosi", "email": "sim@gmail.com",
        "cohort": "2026", "password": "correct-horse"
    }, follow_redirects=True)
    results.append(ok("an outside email address can't open an account",
                      r.status_code == 400 and "email address" in r.text))
    results.append(ok("the rejected form hands back what was typed",
                      'value="Sim Nkosi"' in r.text))

    r = client.post("/register", data={
        "name": "Sim Nkosi", "email": "sim@wethinkcode.co.za",
        "cohort": "2026", "password": "correct-horse"
    }, follow_redirects=True)
    results.append(ok("tutor registers and lands on the dashboard", r.status_code == 200 and "Start a session" in r.text))

    # --- start a workshop --------------------------------------------
    r = client.post("/sessions/start", data={"kind": "workshop", "title": "Recursion clinic"},
                    follow_redirects=True)
    session_id = int(re.search(r"/sessions/(\d+)/qr\.png", r.text).group(1))
    code = re.search(r'<p class="code">([A-Z0-9]{6})', r.text).group(1)
    results.append(ok(f"session {session_id} opens with code {code}", len(code) == 6))

    r = client.get(f"/sessions/{session_id}/qr.png")
    results.append(ok("QR renders as a PNG", r.status_code == 200 and r.content[:4] == b"\x89PNG"))

    # --- a student signs from their own phone (no cookies) ------------
    student = TestClient(app, cookies=None)
    r = student.get(f"/s/{code}")
    results.append(ok("student opens the sign page with no account", r.status_code == 200 and "Sign for Sim Nkosi" in r.text))
    token = re.search(r'name="token" value="([^"]+)"', r.text).group(1)

    r = student.post(f"/s/{code}", data={
        "token": token, "student_name": "Thandi  Mokoena", "strokes": handwriting(0.4),
        "pad_w": 320, "pad_h": 190, "draw_ms": 1900,
    })
    results.append(ok("signature is accepted", r.status_code == 200 and "Signed, Thandi" in r.text))

    # duplicate name -> friendly, not a second row
    r = student.get(f"/s/{code}")
    token2 = re.search(r'name="token" value="([^"]+)"', r.text).group(1)
    r = student.post(f"/s/{code}", data={
        "token": token2, "student_name": "thandi mokoena", "strokes": handwriting(1.1),
        "pad_w": 320, "pad_h": 190, "draw_ms": 1500,
    })
    results.append(ok("signing twice doesn't duplicate the row", "already signed" in r.text))

    # empty pad -> rejected
    r = student.get(f"/s/{code}")
    token3 = re.search(r'name="token" value="([^"]+)"', r.text).group(1)
    r = student.post(f"/s/{code}", data={
        "token": token3, "student_name": "Blank Person", "strokes": "[]",
        "pad_w": 320, "pad_h": 190, "draw_ms": 0,
    })
    results.append(ok("an empty pad is rejected", r.status_code == 400 and "Draw your signature" in r.text))

    # forged token -> rejected
    r = student.post(f"/s/{code}", data={
        "token": "bm90LWEtdG9rZW4.deadbeefdeadbeefdeadbeefdeadbeef",
        "student_name": "Mallory", "strokes": handwriting(2.0),
        "pad_w": 320, "pad_h": 190, "draw_ms": 800,
    })
    results.append(ok("a forged token is rejected", r.status_code == 400))

    # a second student
    other = TestClient(app, cookies=None)
    r = other.get(f"/s/{code}")
    token4 = re.search(r'name="token" value="([^"]+)"', r.text).group(1)
    other.post(f"/s/{code}", data={
        "token": token4, "student_name": "Kagiso Dlamini", "strokes": handwriting(2.7),
        "pad_w": 320, "pad_h": 190, "draw_ms": 2400,
    })

    # --- fallback: sign on the tutor's phone --------------------------
    r = client.get(f"/sessions/{session_id}/sign-here")
    token5 = re.search(r'name="token" value="([^"]+)"', r.text).group(1)
    r = client.post(f"/s/{code}", data={
        "token": token5, "student_name": "Naledi Sithole", "strokes": handwriting(3.3),
        "pad_w": 320, "pad_h": 190, "draw_ms": 2100,
    }, follow_redirects=False)
    results.append(ok("tutor-device fallback records a signature", r.status_code == 303))

    r = client.get(f"/api/sessions/{session_id}/attendees")
    attendees = r.json()["attendees"]
    results.append(ok(f"three distinct signatures on file (got {len(attendees)})", len(attendees) == 3))
    results.append(ok("stroke data survived the round trip", all(a["points"] > 50 for a in attendees)))
    results.append(ok("fallback is flagged honestly",
                      any(a["on_tutor_device"] for a in attendees) and
                      any(not a["on_tutor_device"] for a in attendees)))

    # --- a second peer tutor helps run the workshop -------------------
    helper = TestClient(app, cookies=None)
    r = helper.get(f"/s/{code}")
    results.append(ok("a workshop offers the peer-tutor choice",
                      'value="peer_tutor"' in r.text))
    token6 = re.search(r'name="token" value="([^"]+)"', r.text).group(1)
    r = helper.post(f"/s/{code}", data={
        "token": token6, "student_name": "Bongani Mthembu", "role": "peer_tutor",
        "email": "bongani@student.wethinkcode.co.za", "strokes": handwriting(4.1),
        "pad_w": 320, "pad_h": 190, "draw_ms": 2200,
    })
    results.append(ok("a peer tutor signs in as one", "peer tutor" in r.text))

    r = helper.get(f"/s/{code}")
    token7 = re.search(r'name="token" value="([^"]+)"', r.text).group(1)
    r = helper.post(f"/s/{code}", data={
        "token": token7, "student_name": "Outside Helper", "role": "peer_tutor",
        "email": "helper@gmail.com", "strokes": handwriting(4.6),
        "pad_w": 320, "pad_h": 190, "draw_ms": 1800,
    })
    results.append(ok("peer-tutor credit needs an organisation address",
                      r.status_code == 400 and "email address" in r.text))

    r = client.get(f"/sessions/{session_id}")
    results.append(ok("the peer tutor is listed apart from the students",
                      "Bongani Mthembu" in r.text and "Peer tutors" in r.text))

    # --- photo --------------------------------------------------------
    r = client.post(f"/sessions/{session_id}/media",
                    files={"photo": ("session.jpg", fake_photo(), "image/jpeg")})
    results.append(ok("photo uploads", r.status_code == 200 and r.json()["url"].startswith("/media/")))
    results.append(ok("photo is only served to its owner",
                      client.get(r.json()["url"]).status_code == 200 and
                      TestClient(app, cookies=None).get(r.json()["url"], follow_redirects=False).status_code == 303))

    # --- end, then finish the write-up later --------------------------
    client.post(f"/sessions/{session_id}/end", follow_redirects=False)
    r = client.get("/", follow_redirects=True)
    results.append(ok("session lands in drafts, not lost", "Waiting on a description" in r.text))

    r = student.get(f"/s/{code}")
    results.append(ok("closed session stops accepting signatures", "Nothing to sign here" in r.text))

    client.post(f"/sessions/{session_id}/description", data={
        "title": "Recursion clinic",
        "description": "Traced the call stack by hand for a factorial that never hit its base case, "
                       "then rewrote it together and tested the edge cases.",
    }, follow_redirects=True)
    r = client.get("/", follow_redirects=True)
    results.append(ok("description clears the draft", "Waiting on a description" not in r.text))

    # --- a second, one-on-one session with no photo -------------------
    r = client.post("/sessions/start", data={"kind": "one_on_one", "title": "Git rebase"},
                    follow_redirects=True)
    code2 = re.search(r'<p class="code">([A-Z0-9]{6})', r.text).group(1)
    sid2 = int(re.search(r"/sessions/(\d+)/qr\.png", r.text).group(1))
    s3 = TestClient(app, cookies=None)
    t = re.search(r'name="token" value="([^"]+)"', s3.get(f"/s/{code2}").text).group(1)
    s3.post(f"/s/{code2}", data={"token": t, "student_name": "Lerato Khumalo",
                                 "strokes": handwriting(5.0), "pad_w": 320, "pad_h": 190,
                                 "draw_ms": 1700})
    # Typed into the write-up and then straight out via "End session" — the two
    # used to be separate forms, and everything typed here was thrown away.
    r = client.post(f"/sessions/{sid2}/end",
                    data={"title": "Git rebase", "description": "Untangled a rebase gone wrong, "
                          "walked through reflog and recovering a lost commit."},
                    follow_redirects=True)
    results.append(ok("ending a session keeps the write-up typed alongside it",
                      "Untangled a rebase gone wrong" in r.text
                      and "still needs a description" not in r.text))

    # --- a remote session: signing over a call, recorded as such ------
    r = client.post("/sessions/start", data={"kind": "one_on_one", "mode": "remote",
                                             "title": "Pointers over a call"},
                    follow_redirects=True)
    code3 = re.search(r'<p class="code">([A-Z0-9]{6})', r.text).group(1)
    # A remote session renders no QR, so take the id off the description form.
    sid3 = int(re.search(r"/sessions/(\d+)/description", r.text).group(1))
    results.append(ok("a remote session offers a copyable link, not a QR",
                      'id="sign-link"' in r.text and "/qr.png" not in r.text))
    results.append(ok("the tutor-device fallback is withdrawn when remote",
                      "sign-here" not in r.text))

    remote_student = TestClient(app, cookies=None)
    r = remote_student.get(f"/s/{code3}")
    results.append(ok("the remote sign page says how it will be recorded",
                      "signed remotely" in r.text))
    t = re.search(r'name="token" value="([^"]+)"', r.text).group(1)
    remote_student.post(f"/s/{code3}", data={"token": t, "student_name": "Zanele Mahlangu",
                                             "strokes": handwriting(7.2), "pad_w": 320,
                                             "pad_h": 190, "draw_ms": 2000})

    r = client.get(f"/api/sessions/{sid3}/attendees")
    results.append(ok("a remote signature is flagged remote, not tutor-device",
                      [a["channel"] for a in r.json()["attendees"]] == ["remote"]))

    r = client.get(f"/sessions/{sid3}/sign-here", follow_redirects=False)
    results.append(ok("handing over a phone is refused on a remote session",
                      r.status_code == 400))

    results.append(ok("a link students can't reach from outside is called out",
                      not reaches_off_network("http://192.168.18.7:8000/s/ABC123") and
                      not reaches_off_network("http://localhost:8000/s/ABC123") and
                      not reaches_off_network("http://tutor-laptop.local:8000/s/ABC123") and
                      reaches_off_network("https://idc.example.com/s/ABC123")))

    client.post(f"/sessions/{sid3}/end", follow_redirects=False)
    client.post(f"/sessions/{sid3}/description",
                data={"title": "Pointers over a call",
                      "description": "Screen-shared a segfault, walked the pointer arithmetic "
                                     "back to a stale reference."},
                follow_redirects=True)

    # --- a workshop nobody signed doesn't close quietly ---------------
    r = client.post("/sessions/start", data={"kind": "workshop", "title": "Empty clinic"},
                    follow_redirects=True)
    sid4 = int(re.search(r"/sessions/(\d+)/qr\.png", r.text).group(1))
    r = client.post(f"/sessions/{sid4}/end",
                    data={"title": "Empty clinic", "description": "Nobody turned up."},
                    follow_redirects=True)
    results.append(ok("a workshop with nobody signed asks before it closes",
                      "Nobody has signed yet" in r.text))
    results.append(ok("the write-up survives that refusal",
                      "Nobody turned up." in r.text))
    r = client.get("/", follow_redirects=True)
    results.append(ok("and the session is still open until it's confirmed",
                      "You have a session running" in r.text))

    r = client.post(f"/sessions/{sid4}/end", data={"confirm": "yes"}, follow_redirects=True)
    results.append(ok("confirming closes it and keeps the description",
                      "Nobody turned up." in r.text and "still needs a description" not in r.text))

    # --- the peer tutor's own form ------------------------------------
    bongani = TestClient(app)
    bongani.post("/register", data={
        "name": "Bongani Mthembu", "email": "bongani@student.wethinkcode.co.za",
        "cohort": "2026", "password": "battery-staple",
    }, follow_redirects=True)
    r = bongani.get("/", follow_redirects=True)
    results.append(ok("a workshop they assisted shows on their dashboard",
                      "Co-tutored" in r.text and "Recursion clinic" in r.text
                      and "Sim Nkosi" in r.text))
    r = bongani.get("/export.pdf", follow_redirects=False)
    results.append(ok("and it reaches their own export",
                      r.status_code == 200 and r.content[:5] == b"%PDF-"))
    r = bongani.get(f"/sessions/{session_id}", follow_redirects=False)
    results.append(ok("but they can't edit the session they only assisted on",
                      r.status_code == 404))

    # --- export -------------------------------------------------------
    r = client.get("/export")
    results.append(ok("export page lists a month", r.status_code == 200 and "Download" in r.text))

    r = client.get("/export.pdf")
    pdf = r.content
    results.append(ok(f"PDF exports ({len(pdf) // 1024} KB)",
                      r.status_code == 200 and pdf[:5] == b"%PDF-"))
    # Kept next to the script so the export can actually be eyeballed after a run.
    sample = Path(__file__).resolve().parent / "sample-export.pdf"
    sample.write_bytes(pdf)

    r = TestClient(app, cookies=None).get("/export.pdf", follow_redirects=False)
    results.append(ok("export requires a login", r.status_code == 303))

    print()
    print(f"sample export written to {sample}")
    passed = sum(1 for x in results if x)
    print(f"{passed}/{len(results)} passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
