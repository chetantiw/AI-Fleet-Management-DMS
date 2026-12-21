"""
Driver management while the DMS is running, for commands from the fleet platform (ThingsBoard RPC).

  enrol(name)   take face samples of whoever sits in the driver's seat from the live camera
                (the camera stays open: no DMS stop, no sudo) and add them to the gallery
  remove(name)  delete a driver from the gallery
  listing()     enrolled drivers and their sample counts
  who()         who the DMS sees in the seat now

Commands come in on the MQTT thread; the camera work happens in frame(), called from the main
loop, so the gallery and the identity tracker are only changed between frames. Changes take
effect at once: the running identity tracker gets the new gallery. The same gallery file is used
by `dms drivers ...` (drivers.py), so both ways of enrolling see each other's drivers.

Progress and results go to the platform as the client attribute `driver_job` (shown on the
dashboard's Drivers panel) and the list as `drivers`. Face samples and photos stay on the device.
"""
import os
import re
import threading
import time

import cv2
import numpy as np

import frs

NAME_RE = re.compile(r"^[\w .'\-]{2,60}$", re.UNICODE)


class DriverAdmin:
    SHOTS = 8              # face samples per driver (as drivers.py)
    MIN_GAP_S = 0.6        # between samples
    SAME = 0.97            # after the first 3, skip a sample this similar to one already taken
    TIMEOUT_S = 45.0       # give up if not enough good samples by then

    def __init__(self, gallery_path, data_dir, ident, log=print, publish=None):
        self.path, self.data_dir, self.ident, self.log = gallery_path, data_dir, ident, log
        self.publish = publish or (lambda attrs: None)      # callback(dict) -> client attributes
        self.lock = threading.Lock()
        self.job = None            # dict(name, t0, embs, frames, last) while enrolling
        self.pending = None        # enrol request waiting for the main loop
        self.last_msg = ""

    # ------------------------------------------------------------------ helpers
    def _gallery(self):
        return frs.Gallery(self.path)

    def _counts(self, gal=None):
        gal = gal or self._gallery()
        out = {}
        for n in gal.names:
            out[n] = out.get(n, 0) + 1
        return dict(sorted(out.items()))

    def _status(self, msg, **extra):
        self.last_msg = msg
        self.log("drivers:", msg)
        self.publish(dict({"driver_job": msg, "driver_job_ts": int(time.time() * 1000)}, **extra))

    def _apply(self, gal):
        """Give the running identity tracker the new gallery and identify the driver afresh."""
        self.ident.gal = gal if gal.names else None
        self.ident.current, self.ident.template = None, None
        self.ident.votes.clear()
        self.ident.unknowns = []
        self.publish_list(gal)

    def publish_list(self, gal=None):
        c = self._counts(gal)
        self.publish({"drivers": ", ".join(c) if c else "none", "drivers_count": len(c)})

    @staticmethod
    def clean_name(name):
        name = " ".join(str(name or "").split())
        if not NAME_RE.match(name):
            raise ValueError("give a name of 2-60 letters, digits, spaces, . ' or -")
        return name

    # ------------------------------------------------------------------ commands (MQTT thread)
    def enrol(self, name):
        name = self.clean_name(name)
        with self.lock:
            if self.job is not None or self.pending is not None:
                busy = (self.job or self.pending)["name"]
                raise RuntimeError(f"already enrolling {busy}; wait for it to finish")
            self.pending = {"name": name}
        self._status(f"Enrolling {name}: sit normally, look ahead, then slowly turn the head a little "
                     f"left, right, up and down (0/{self.SHOTS})")
        return {"started": True, "name": name, "message": self.last_msg}

    def cancel(self):
        with self.lock:
            j = self.job or self.pending
            self.job = self.pending = None
        if j is None:
            return {"cancelled": False, "message": "nothing to cancel"}
        self._status(f"Enrolment of {j['name']} cancelled")
        return {"cancelled": True}

    def remove(self, name):
        name = " ".join(str(name or "").split())
        with self.lock:
            if self.job is not None and self.job["name"] == name:
                raise RuntimeError(f"{name} is being enrolled right now")
            gal = self._gallery()
            if name not in gal.names:
                raise ValueError(f"{name} is not enrolled; enrolled: {', '.join(self._counts(gal)) or 'none'}")
            n = gal.remove(name)
            self._apply(gal)
        self._status(f"Removed {name} ({n} samples)")
        return {"removed": name, "samples": n, "drivers": list(self._counts())}

    def listing(self):
        c = self._counts()
        self.publish_list()
        return {"drivers": c, "count": len(c)}

    def who(self):
        cur = self.ident.current
        return {"driver": cur or "", "status": "none" if cur is None else
                "unknown" if cur.startswith("Unknown") else "verified",
                "similarity": round(float(self.ident.current_sim or 0.0), 2) if cur else None,
                "match_at": frs.MATCH_THR}

    # ------------------------------------------------------------------ main loop
    def frame(self, t, frame, face_seen, embedding, good):
        """Called for every frame from the DMS loop (cheap unless enrolling)."""
        if self.job is None and self.pending is None:
            return
        with self.lock:
            if self.job is None and self.pending is not None:
                self.job = dict(name=self.pending["name"], t0=time.monotonic(), embs=[], frames=[],
                                last=0.0)
                self.pending = None
            j = self.job
        if j is None:
            return
        now = time.monotonic()
        if face_seen and embedding is not None and good and now - j["last"] >= self.MIN_GAP_S:
            e = np.asarray(embedding, np.float32)
            dup = len(j["embs"]) >= 3 and any(float(e @ x) > self.SAME for x in j["embs"])
            if not dup:
                j["embs"].append(e)
                j["frames"].append(cv2.resize(frame, (frame.shape[1] // 2, frame.shape[0] // 2)))
                j["last"] = now
                if len(j["embs"]) < self.SHOTS:
                    self._status(f"Enrolling {j['name']}: {len(j['embs'])}/{self.SHOTS} good shots")
        if len(j["embs"]) >= self.SHOTS:
            self._finish(j)
        elif now - j["t0"] > self.TIMEOUT_S:
            with self.lock:
                self.job = None
            self._status(f"Not enrolled {j['name']}: only {len(j['embs'])} good shots in "
                         f"{self.TIMEOUT_S:.0f} s. Check the light, that the face is in view and not "
                         f"turned or blurred, then try again.")

    def _finish(self, j):
        E = np.array(j["embs"])
        with self.lock:
            self.job = None
        if float((E @ E.T).min()) < frs.MATCH_THR:
            self._status(f"Not enrolled {j['name']}: the shots disagree (more than one person in view?). "
                         f"Try again with only the driver in front of the camera.")
            return
        with self.lock:
            gal = self._gallery()
            clash, sim = gal.match(E.mean(0) / np.linalg.norm(E.mean(0)))
            replaced = j["name"] in gal.names
            if replaced:
                gal.remove(j["name"])
            gal.add(j["name"], list(E))
            self._apply(gal)
        folder = os.path.join(self.data_dir, "enrol", j["name"].replace("/", "_"))
        os.makedirs(folder, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for i, fr in enumerate(j["frames"]):
            cv2.imwrite(os.path.join(folder, f"{stamp}_{i}.jpg"), fr, [cv2.IMWRITE_JPEG_QUALITY, 85])
        note = ""
        if clash and clash != j["name"]:
            note = f" Note: this face also looks like {clash} ({sim:.2f}); check it is not the same person."
        self._status(f"Enrolled {j['name']} with {len(E)} samples" + (" (replaced the old ones)" if replaced
                                                                      else "") + "." + note)
