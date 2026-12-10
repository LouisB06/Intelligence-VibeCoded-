"""Seeded synthetic world generator.

Produces *source records* (what an ingestion pipeline would see) and, separately, *ground truth* (which records
describe the same real-world synthetic entity). Everything generated is fictional and carries origin=SYNTHETIC
when loaded. The same (seed, scale) always yields byte-identical output.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from atlas.synth import vocab as V
from atlas.textutil import NICKNAMES

ANCHOR = datetime(2025, 1, 1)  # fixed "now" so output never depends on the wall clock
_INV_NICK: dict[str, list[str]] = {}
for _n, _c in NICKNAMES.items():
    _INV_NICK.setdefault(_c, []).append(_n)


@dataclass
class SynthConfig:
    seed: int = 42
    scale: float = 1.0
    n_persons: int = 25_000
    n_orgs: int = 10_000
    n_locations: int = 5_000
    n_events: int = 50_000
    n_relationships: int = 100_000
    n_documents: int = 20_000
    n_infrastructure: int = 800
    n_assets: int = 1_500
    n_transactions: int = 4_000
    person_dup_rate: float = 0.12
    org_dup_rate: float = 0.10
    location_dup_rate: float = 0.05
    event_conflict_rate: float = 0.03
    error_rate: float = 0.01  # records carrying a wrong value

    def scaled(self) -> SynthConfig:
        if self.scale == 1.0:
            return self
        f = self.scale
        kw: dict[str, Any] = {k: max(20, int(v * f)) for k, v in self.__dict__.items() if k.startswith("n_")}
        return SynthConfig(**{**self.__dict__, **kw, "scale": 1.0})


@dataclass
class SynthWorld:
    config: SynthConfig
    sources: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    record_truth: dict[str, str] = field(default_factory=dict)  # record_id -> true entity id
    kinds: dict[str, str] = field(default_factory=dict)  # true id -> ontology entity type
    planted_anomalies: list[dict[str, Any]] = field(default_factory=list)
    doc_mentions: dict[str, list[str]] = field(default_factory=dict)  # doc record id -> true ids mentioned
    truth_edges: int = 0

    def stats(self) -> dict[str, Any]:
        by_kind: dict[str, int] = {}
        for k in self.kinds.values():
            by_kind[k] = by_kind.get(k, 0) + 1
        return {
            "true_entities": by_kind,
            "source_rows": {k: len(v) for k, v in self.sources.items()},
            "records_with_truth": len(self.record_truth),
            "planted_anomalies": len(self.planted_anomalies),
        }


# ---------------------------------------------------------------- noise helpers
def typo(s: str, rng: random.Random) -> str:
    if len(s) < 4:
        return s
    i = rng.randrange(1, len(s) - 1)
    op = rng.randrange(4)
    if op == 0:
        return s[:i] + s[i + 1] + s[i] + s[i + 2 :]
    if op == 1:
        return s[:i] + s[i + 1 :]
    if op == 2:
        return s[:i] + rng.choice("abcdefghijklmnopqrstuvwxyz") + s[i + 1 :]
    return s[:i] + s[i] + s[i:]


def person_name_variant(first: str, mid: str, last: str, rng: random.Random) -> str:
    r = rng.random()
    if r < 0.30:
        nick = _INV_NICK.get(first.lower())
        return f"{rng.choice(nick).title() if nick else first} {last}"
    if r < 0.45:
        return f"{last}, {first}"
    if r < 0.60:
        return f"{first[0]}. {last}"
    if r < 0.75:
        return f"{typo(first, rng)} {last}" if rng.random() < 0.5 else f"{first} {typo(last, rng)}"
    if r < 0.85:
        return f"{first} {last}".upper()
    return f"{first} {mid + '. ' if mid else ''}{last}"


def org_name_variant(name: str, rng: random.Random) -> str:
    parts = name.split()
    r = rng.random()
    if r < 0.30 and len(parts) > 2:
        return " ".join(parts[:-1]) + " " + rng.choice(V.SUFFIX)  # different legal suffix
    if r < 0.45:
        return "The " + name
    if r < 0.60:
        return name.replace("Logistics", "Logistic").replace("Systems", "Sys.").replace("International", "Intl")
    if r < 0.75:
        return typo(name, rng)
    if r < 0.85:
        return name.upper()
    return " ".join(parts[:-1]) if len(parts) > 2 else name.lower()


def fmt_address(num: int, street: str, stype: str, city: str, rng: random.Random, variant: bool) -> str:
    if not variant:
        return f"{num} {street} {stype}, {city}"
    abbr = {
        "Street": "St",
        "Road": "Rd",
        "Avenue": "Ave",
        "Lane": "Ln",
        "Drive": "Dr",
        "Court": "Ct",
        "Place": "Pl",
        "Boulevard": "Blvd",
        "Square": "Sq",
    }[stype]
    return rng.choice(
        [f"{num} {street} {abbr}, {city}", f"{num}, {street} {stype}, {city}".lower(), f"{street} {abbr} {num}, {city}"]
    )


def fmt_phone(digits: str, rng: random.Random, variant: bool) -> str:
    if not variant:
        return f"+{digits[:2]} {digits[2:5]} {digits[5:]}"
    return rng.choice([f"+{digits}", f"00{digits[:2]}-{digits[2:5]}-{digits[5:]}", f"({digits[2:5]}) {digits[5:]}"])


def _date(rng: random.Random, y0: int, y1: int) -> date:
    return date(y0, 1, 1) + timedelta(days=rng.randrange((date(y1, 12, 31) - date(y0, 1, 1)).days))


def _iso(d: date | datetime) -> str:
    return d.isoformat()


class _Builder:
    def __init__(self, cfg: SynthConfig) -> None:
        self.cfg = cfg.scaled()
        self.rng = random.Random(cfg.seed)
        self.w = SynthWorld(config=self.cfg)
        self.records: dict[str, list[str]] = {}  # true id -> record ids (all sources)
        self.true: dict[str, dict[str, Any]] = {}  # true id -> true attributes
        self.counter: dict[str, int] = {}

    # --- bookkeeping
    def next_id(self, prefix: str) -> str:
        self.counter[prefix] = self.counter.get(prefix, 0) + 1
        return f"{prefix}{self.counter[prefix]:06d}"

    def emit(self, source: str, tid: str, rid: str, row: dict[str, Any]) -> str:
        """Append a source record. The id prefix comes from the caller; the number is a global sequence (unique)."""
        self.seq = getattr(self, "seq", 0) + 1
        rid = f"{rid.split('-')[0]}-{self.seq:07d}"
        self.w.sources.setdefault(source, []).append({"record_id": rid, **row})
        self.w.record_truth[rid] = tid
        self.records.setdefault(tid, []).append(rid)
        return rid

    def ref(self, tid: str) -> str:
        return self.rng.choice(self.records[tid])

    def drop(self, row: dict[str, Any], keys: tuple[str, ...], p: float) -> None:
        for k in keys:
            if self.rng.random() < p:
                row[k] = None

    # --- entities
    def address(self, city: tuple[str, str, float, float]) -> dict[str, Any]:
        r = self.rng
        a = {
            "num": r.randrange(1, 300),
            "street": r.choice(V.STREETS),
            "stype": r.choice(V.STREET_TYPES),
            "city": city[0],
            "country": city[1],
            "postcode": f"{r.choice('ABCDEFGHJKLMNPRSTUVWXYZ')}{r.choice('ABCDEFGHJKLMNPRSTUVWXYZ')}{r.randrange(1, 99)} {r.randrange(1, 9)}{r.choice('ABDEFGHJLNPQRSTUWXYZ')}{r.choice('ABDEFGHJLNPQRSTUWXYZ')}",
        }
        return a

    def gen_locations(self) -> None:
        r, cfg = self.rng, self.cfg
        for _ in range(cfg.n_locations):
            city = r.choice(V.CITIES)
            tid = self.next_id("L")
            kind = r.choice(
                ["district", "port_area", "industrial_zone", "office_park", "logistics_hub", "residential_area"]
            )
            lat, lon = city[2] + r.uniform(-0.12, 0.12), city[3] + r.uniform(-0.15, 0.15)
            addr = self.address(city)
            name = f"{city[0]} {r.choice(V.STREETS)} {kind.replace('_', ' ').title()}"
            self.true[tid] = {"name": name, "city": city, "addr": addr, "lat": lat, "lon": lon}
            self.w.kinds[tid] = "Location"
            row = {
                "name": name,
                "location_kind": kind,
                "latitude": round(lat, 5),
                "longitude": round(lon, 5),
                "country": city[1],
                "address": fmt_address(addr["num"], addr["street"], addr["stype"], city[0], r, False),
                "postcode": addr["postcode"],
            }
            self.drop(row, ("location_kind", "postcode"), 0.1)
            self.emit("locations", tid, f"LOC-{len(self.records) + 1:06d}-a", row)
            if r.random() < cfg.location_dup_rate:
                d = dict(row)
                d["name"] = name.upper() if r.random() < 0.5 else typo(name, r)
                d["latitude"], d["longitude"] = (
                    round(lat + r.uniform(-0.002, 0.002), 5),
                    round(lon + r.uniform(-0.002, 0.002), 5),
                )
                d["postcode"] = None
                self.emit("locations", tid, f"LOC-{len(self.records)}-b", d)

    def gen_persons(self) -> None:
        r, cfg = self.rng, self.cfg
        locs = [t for t, k in self.w.kinds.items() if k == "Location"]
        for _ in range(cfg.n_persons):
            tid = self.next_id("P")
            first, last = r.choice(V.FIRST), r.choice(V.LAST)
            mid = r.choice("ABCDEFGHJKLMNPRSTW") if r.random() < 0.2 else ""
            home = self.true[r.choice(locs)]
            cc = home["city"][1]
            dob = _date(r, 1950, 2003)
            addr = self.address(home["city"])
            digits = f"{r.randrange(10, 99)}{r.randrange(10**8, 10**9)}"
            t = {
                "first": first,
                "mid": mid,
                "last": last,
                "dob": dob,
                "cc": cc,
                "nid": f"{cc}{r.randrange(10**8, 10**9)}",
                "email": f"{first.lower()}.{last.lower()}{r.randrange(1, 999)}@mail.example",
                "phone": digits,
                "addr": addr,
            }
            self.true[tid] = t
            self.w.kinds[tid] = "Person"
            base = f"{first} {mid + '. ' if mid else ''}{last}"
            use_hr = r.random() < 0.25
            self._person_record(tid, t, base, use_hr, noisy=False)
            if r.random() < cfg.person_dup_rate:
                for _k in range(1 + (r.random() < 0.15)):
                    self._person_record(tid, t, base, r.random() < 0.7, noisy=True)

    def _person_record(self, tid: str, t: dict[str, Any], base: str, hr: bool, noisy: bool) -> None:
        r, cfg = self.rng, self.cfg
        name = person_name_variant(t["first"], t["mid"], t["last"], r) if noisy else base
        true_dob: date = t["dob"]
        dob: date | None = true_dob
        if r.random() < cfg.error_rate * (3 if noisy else 1):  # incorrect record: day/month swapped or off-by-years
            dob = (
                true_dob.replace(day=min(true_dob.month, 28), month=min(true_dob.day, 12))
                if r.random() < 0.5
                else true_dob.replace(year=min(2003, true_dob.year + r.choice([-3, -2, 2, 3])))
            )
        addr = t["addr"]
        a = fmt_address(addr["num"], addr["street"], addr["stype"], addr["city"], r, noisy and r.random() < 0.6)
        if noisy and r.random() < 0.25:  # moved house
            a = fmt_address(r.randrange(1, 300), r.choice(V.STREETS), r.choice(V.STREET_TYPES), addr["city"], r, False)
        phone = fmt_phone(t["phone"], r, noisy)
        rec_ts = _iso(ANCHOR - timedelta(days=r.randrange(1, 900)))
        n = len(self.records) + 1
        if not hr:
            row = {
                "full_name": name,
                "dob": dob.strftime("%d/%m/%Y") if noisy and r.random() < 0.5 and dob else (_iso(dob) if dob else None),
                "nationality": t["cc"],
                "national_id": t["nid"],
                "email": t["email"],
                "phone": phone,
                "address": a,
                "updated_at": rec_ts,
            }
            self.drop(row, ("nationality", "email", "phone", "address"), 0.15 if not noisy else 0.3)
            if noisy:
                self.drop(row, ("national_id", "dob"), 0.4)
            self.emit("civil_registry", tid, f"CR-{n:07d}", row)
        else:
            parts = name.split(",") if "," in name else name.rsplit(" ", 1)
            gn, fn = (parts[1].strip(), parts[0].strip()) if "," in name else (parts[0], parts[-1])
            row = {
                "given_name": gn,
                "family_name": fn,
                "birth_date": _iso(dob) if dob else None,
                "email": t["email"] if not noisy or r.random() < 0.6 else None,
                "mobile": phone,
                "home_address": a,
                "national_id": t["nid"] if r.random() < 0.25 else None,
                "last_seen": rec_ts,
            }
            self.drop(row, ("birth_date", "mobile", "home_address"), 0.2 if not noisy else 0.35)
            self.emit("hr_feed", tid, f"HR-{n:07d}", row)

    def new_org(
        self,
        kind: str | None = None,
        home: str | None = None,
        addr: dict[str, Any] | None = None,
        dup: bool | None = None,
    ) -> str:
        r = self.rng
        if not hasattr(self, "_loc_ids"):
            self._loc_ids = [t for t, k in self.w.kinds.items() if k == "Location"]
        locs = self._loc_ids
        tid = self.next_id("O")
        kind = kind or r.choices(["Organisation", "Company", "Supplier"], weights=[25, 55, 20])[0]
        name = f"{r.choice(V.ORG_A)} {r.choice(V.ORG_B)} {r.choice(V.SUFFIX)}"
        home = home or r.choice(locs)
        city = self.true[home]["city"]
        t = {
            "name": name,
            "kind": kind,
            "sector": r.choice(V.SECTORS),
            "country": city[1],
            "reg": f"{city[1]}-{r.randrange(10**6, 10**7)}",
            "inc": _date(r, 1970, 2022),
            "addr": addr or self.address(city),
            "home": home,
        }
        self.true[tid] = t
        self.w.kinds[tid] = kind
        self._org_record(tid, t, noisy=False)
        if (r.random() < self.cfg.org_dup_rate) if dup is None else dup:
            self._org_record(tid, t, noisy=True)
        return tid

    def gen_orgs(self) -> None:
        for _ in range(self.cfg.n_orgs):
            self.new_org()

    def _org_record(self, tid: str, t: dict[str, Any], noisy: bool) -> None:
        r = self.rng
        name = org_name_variant(t["name"], r) if noisy else t["name"]
        a = t["addr"]
        addr = fmt_address(a["num"], a["street"], a["stype"], a["city"], r, noisy and r.random() < 0.6)
        n = len(self.records) + 1
        # a company may also appear in the supplier master (and vice-versa) -> cross-type duplicate
        as_supplier = (t["kind"] == "Supplier") != (noisy and r.random() < 0.4)
        if as_supplier:
            row = {
                "supplier_name": name,
                "sector": t["sector"],
                "country": t["country"],
                "reg_no": t["reg"] if not noisy or r.random() < 0.5 else None,
                "address": addr,
                "lead_time_days": r.randrange(2, 90),
            }
            self.drop(row, ("sector", "address"), 0.15)
            self.emit("supplier_master", tid, f"SUP-{n:07d}", row)
        else:
            row = {
                "legal_name": name,
                "entity_kind": "Company" if t["kind"] != "Organisation" else "Organisation",
                "registration_id": t["reg"] if not noisy or r.random() < 0.5 else None,
                "jurisdiction": t["country"],
                "sector": t["sector"],
                "incorporated": _iso(t["inc"]),
                "registered_address": addr,
                "status": r.choice(["active", "active", "active", "dissolved"]),
            }
            self.drop(row, ("sector", "incorporated", "registered_address"), 0.15 if not noisy else 0.3)
            self.emit("corporate_registry", tid, f"CORP-{n:07d}", row)

    def gen_infra_assets_events_tx(self) -> None:
        r, cfg = self.rng, self.cfg
        locs = [t for t, k in self.w.kinds.items() if k == "Location"]
        orgs = [t for t, k in self.w.kinds.items() if k in ("Organisation", "Company", "Supplier")]
        for _ in range(cfg.n_infrastructure):
            tid = self.next_id("I")
            loc_id = r.choice(locs)
            loc = self.true[loc_id]
            kind = r.choice(V.INFRA_KINDS)
            self.w.kinds[tid] = "Infrastructure"
            self.true[tid] = {"loc": loc, "loc_id": loc_id, "country": loc["city"][1]}
            self.emit(
                "infrastructure",
                tid,
                f"INF-{len(self.records) + 1:06d}",
                {
                    "name": f"{loc['city'][0]} {kind.replace('_', ' ').title()} {r.randrange(1, 99)}",
                    "infra_kind": kind,
                    "capacity": r.randrange(10, 5000),
                    "latitude": round(loc["lat"], 5),
                    "longitude": round(loc["lon"], 5),
                    "criticality": r.randrange(1, 6),
                    "operator": None,
                },
            )
        for _ in range(cfg.n_assets):
            tid = self.next_id("A")
            self.w.kinds[tid] = "Asset"
            kind = r.choice(V.ASSET_KINDS)
            self.emit(
                "assets",
                tid,
                f"AST-{len(self.records) + 1:06d}",
                {
                    "name": f"{kind.replace('_', ' ').title()} {r.randrange(1000, 9999)}",
                    "asset_kind": kind,
                    "identifier": f"AS{r.randrange(10**6, 10**7)}",
                    "value_estimate": round(r.lognormvariate(12, 1.2), 2),
                    "currency": r.choice(["EUR", "USD", "GBP"]),
                },
            )
        for _ in range(cfg.n_events):
            tid = self.next_id("E")
            self.w.kinds[tid] = "Event"
            ev_loc = r.choice(locs)
            kind = r.choice(V.EVENT_KINDS)
            when = datetime(2015, 1, 1) + timedelta(
                seconds=r.randrange(int((ANCHOR - datetime(2015, 1, 1)).total_seconds()))
            )
            self.true[tid] = {"when": when, "loc": ev_loc}
            rec = {
                "title": f"{kind.replace('_', ' ').title()} #{r.randrange(100, 99999)}",
                "event_kind": kind,
                "occurred_at": _iso(when),
                "location_ref": None,
                "reported_at": _iso(when + timedelta(days=r.randrange(0, 20))),
            }
            self.emit("events", tid, f"EVT-{len(self.records) + 1:07d}", {**rec, "location_ref": self.ref(ev_loc)})
            if r.random() < cfg.event_conflict_rate:  # conflicting timestamp reported by a second feed
                self.emit(
                    "events",
                    tid,
                    f"EVT-{len(self.records) + 1:07d}x",
                    {
                        **rec,
                        "title": str(rec["title"]).upper(),
                        "occurred_at": _iso(when + timedelta(hours=r.choice([-30, -5, 7, 26, 72]))),
                        "location_ref": self.ref(ev_loc),
                        "reported_at": _iso(when + timedelta(days=r.randrange(21, 60))),
                    },
                )
        self._orgs = orgs
        for _ in range(cfg.n_transactions):
            tid = self.next_id("T")
            self.w.kinds[tid] = "Transaction"
            when = datetime(2018, 1, 1) + timedelta(days=r.randrange(2500))
            payer, payee = r.sample(orgs, 2)
            self.true[tid] = {"payer": payer, "payee": payee}
            self.emit(
                "transactions",
                tid,
                f"TX-{len(self.records) + 1:07d}",
                {
                    "amount": round(r.lognormvariate(9, 1.5), 2),
                    "currency": r.choice(["EUR", "USD", "GBP"]),
                    "occurred_at": _iso(when),
                    "reference": f"INV{r.randrange(10**6, 10**7)}",
                    "channel": r.choice(["wire", "card", "cheque"]),
                },
            )

    # ------------------------------------------------------------- relationships
    def biased(self, seq: list[str]) -> str:
        """Heavy-tailed choice: early items become hubs (realistic degree skew)."""
        return seq[int(len(seq) * self.rng.random() ** 2.2)]

    def rel(
        self,
        feed: str,
        rtype: str,
        a: str,
        b: str,
        *,
        vf: date | None = None,
        vt: date | None = None,
        conflict: bool = True,
        **props: Any,
    ) -> None:
        r = self.rng
        vf = vf or _date(r, 2005, 2023)
        if vt is None and r.random() < 0.30:
            vt = min(date(2024, 12, 31), vf + timedelta(days=r.randrange(200, 3500)))
        rep = min(ANCHOR.date(), vf + timedelta(days=r.randrange(0, 400)))
        claim = r.choices(["confirmed", "reported", "alleged"], weights=[70, 22, 8])[0]
        base = {
            "rel_id": None,
            "rel_type": rtype,
            "valid_from": _iso(vf),
            "valid_to": _iso(vt) if vt else None,
            "reported_at": _iso(rep),
            "claim_status": claim,
            "share_pct": None,
            "title": None,
            "commodity": None,
            "volume": None,
            "role": None,
            **props,
        }
        for i in range(1 + (conflict and r.random() < 0.03)):  # 3%: a second feed asserts shifted dates
            row = dict(base, source_ref=self.ref(a), target_ref=self.ref(b))
            if i:
                row["valid_from"] = _iso(vf + timedelta(days=r.choice([-400, -90, 45, 200])))
                row["claim_status"] = "reported"
            row["rel_id"] = f"{feed[:3].upper()}-{len(self.w.sources.get(feed, [])) + 1:07d}"
            self.w.sources.setdefault(feed, []).append(row)
        self.w.truth_edges += 1

    def gen_relationships(self) -> None:
        r, cfg = self.rng, self.cfg
        kinds = self.w.kinds

        def pool(*ks: str) -> list[str]:
            return [t for t, k in kinds.items() if k in ks]

        persons, orgs = pool("Person"), pool("Organisation", "Company", "Supplier")
        corp = pool("Organisation", "Company")
        suppliers, infra, assets, events, locs = (
            pool("Supplier"),
            pool("Infrastructure"),
            pool("Asset"),
            pool("Event"),
            pool("Location"),
        )
        for lst in (persons, orgs, corp, suppliers, events):
            r.shuffle(lst)
        n_tx = len([1 for k in kinds.values() if k == "Transaction"])
        n_conn = int(cfg.n_relationships * 0.02)
        rest = max(0, cfg.n_relationships - 2 * n_tx - n_conn)
        share = {
            "OWNS": 0.10,
            "DIRECTS": 0.07,
            "EMPLOYS": 0.22,
            "LOCATED_AT": 0.20,
            "SUPPLIES": 0.13,
            "PARTICIPATED_IN": 0.22,
            "ASSOC": 0.06,
        }
        n = {k: int(rest * v) for k, v in share.items()}
        own, ops = "ownership_filings", "operations_feed"
        for _ in range(n["OWNS"]):
            x = r.random()
            if x < 0.55:
                self.rel(
                    own,
                    "OWNS",
                    self.biased(persons),
                    self.biased(orgs),
                    share_pct=round(r.choice([5, 10, 25, 33.3, 50, 51, 75, 100]), 1),
                )
            elif x < 0.85:
                a, b = r.sample(orgs, 2)
                self.rel(own, "OWNS", a, b, share_pct=round(r.choice([10, 25, 51, 100]), 1))
            elif x < 0.925 and infra:
                self.rel(own, "OWNS", self.biased(orgs), r.choice(infra), share_pct=100.0)
            elif assets:
                self.rel(own, "OWNS", self.biased(orgs), r.choice(assets), share_pct=100.0)
        for _ in range(n["DIRECTS"]):
            self.rel(own, "DIRECTS", self.biased(persons), self.biased(corp))
        for i in range(n["EMPLOYS"]):
            self.rel(
                ops,
                "EMPLOYS",
                self.biased(corp),
                persons[i % len(persons)],
                title=r.choice(["Analyst", "Manager", "Engineer", "Operator", "Director", "Clerk", "Buyer"]),
            )
        for _ in range(n["LOCATED_AT"]):
            x = r.random()
            if x < 0.6:
                o = r.choice(orgs)
                self.rel(ops, "LOCATED_AT", o, self.true[o]["home"], conflict=False)
            elif x < 0.8 and infra:
                i_ = r.choice(infra)
                self.rel(ops, "LOCATED_AT", i_, self.true[i_]["loc_id"], conflict=False)
            else:
                self.rel(ops, "LOCATED_AT", r.choice(persons), r.choice(locs))
        tiers = {s: r.choices([1, 2, 3], weights=[40, 35, 25])[0] for s in suppliers}
        t1, t2, t3 = ([s for s in suppliers if tiers[s] == t] for t in (1, 2, 3))
        buyers = corp + infra
        for _ in range(n["SUPPLIES"]):
            x, com = r.random(), r.choice(V.COMMODITIES)
            vol = round(r.lognormvariate(6, 1), 1)
            if x < 0.3 and t3 and t2:
                self.rel(ops, "SUPPLIES", r.choice(t3), r.choice(t2), commodity=com, volume=vol)
            elif x < 0.6 and t2 and t1:
                self.rel(ops, "SUPPLIES", r.choice(t2), r.choice(t1), commodity=com, volume=vol)
            elif t1 and buyers:
                self.rel(ops, "SUPPLIES", self.biased(t1), self.biased(buyers), commodity=com, volume=vol)
        for _ in range(n["PARTICIPATED_IN"]):
            who = self.biased(persons) if r.random() < 0.6 else r.choice(orgs)
            self.rel(
                ops,
                "PARTICIPATED_IN",
                who,
                r.choice(events),
                role=r.choice(["attendee", "organiser", "witness", "counterparty"]),
                conflict=False,
            )
        for _ in range(n["ASSOC"]):
            a, b = r.sample(persons, 2)
            self.rel(ops, "ASSOCIATED_WITH", a, b)
        for _ in range(n_conn):
            if len(infra) > 1:
                a, b = r.sample(infra, 2)
                self.rel(ops, "CONNECTED_TO", a, b)
        for tid, t in [(k, v) for k, v in self.true.items() if kinds[k] == "Transaction"]:
            self.rel(ops, "ASSOCIATED_WITH", t["payer"], tid, role="payer", conflict=False)
            self.rel(ops, "ASSOCIATED_WITH", tid, t["payee"], role="payee", conflict=False)
        self._pools = {
            "persons": persons,
            "orgs": orgs,
            "corp": corp,
            "suppliers": suppliers,
            "infra": infra,
            "events": events,
            "locs": locs,
        }

    # ------------------------------------------------------------ planted anomalies
    def plant_anomalies(self) -> None:
        r, cfg, p = self.rng, self.cfg, self._pools
        own, ops = "ownership_filings", "operations_feed"
        f = max(cfg.n_persons / 25_000, 0.02)
        for _ in range(max(1, int(6 * f))):  # shell rings: circular ownership, shared address & director
            home = r.choice(p["locs"])
            addr = self.address(self.true[home]["city"])
            ring = [self.new_org("Company", home, addr, dup=False) for _ in range(r.randrange(4, 7))]
            director = r.choice(p["persons"])
            for i, o in enumerate(ring):
                self.rel(own, "OWNS", o, ring[(i + 1) % len(ring)], share_pct=100.0, conflict=False)
                self.rel(own, "DIRECTS", director, o, conflict=False)
            self.w.planted_anomalies.append(
                {
                    "type": "ownership_cycle_shared_address",
                    "truth_ids": ring + [director],
                    "description": "circular 100% ownership among companies sharing one registered address and one director",
                }
            )
        for _ in range(max(1, int(5 * f))):  # hub director
            hub = r.choice(p["persons"])
            targets = r.sample(p["corp"], min(len(p["corp"]), r.randrange(30, 61)))
            for o in targets:
                self.rel(own, "DIRECTS", hub, o, conflict=False)
            self.w.planted_anomalies.append(
                {
                    "type": "hub_director",
                    "truth_ids": [hub],
                    "description": f"one person directs {len(targets)} companies",
                }
            )
        for _ in range(max(1, int(3 * f))):  # supplier concentration
            s = r.choice(p["suppliers"]) if p["suppliers"] else r.choice(p["orgs"])
            buyers = r.sample(p["corp"], min(len(p["corp"]), r.randrange(120, 200)))
            for b in buyers:
                self.rel(
                    ops, "SUPPLIES", s, b, commodity="components", volume=round(r.uniform(50, 500), 1), conflict=False
                )
            self.w.planted_anomalies.append(
                {
                    "type": "supplier_concentration",
                    "truth_ids": [s],
                    "description": f"one supplier feeds {len(buyers)} buyers",
                }
            )
        for _ in range(max(1, int(3 * f))):  # burst of new relationships in one month
            o = r.choice(p["orgs"])
            month0 = date(2023, r.randrange(1, 12), 1)
            for ev in r.sample(p["events"], min(40, len(p["events"]))):
                self.rel(
                    ops,
                    "PARTICIPATED_IN",
                    o,
                    ev,
                    vf=month0 + timedelta(days=r.randrange(28)),
                    vt=None,
                    role="attendee",
                    conflict=False,
                )
            self.w.planted_anomalies.append(
                {
                    "type": "relationship_burst",
                    "truth_ids": [o],
                    "description": f"40 new event participations within {month0:%Y-%m}",
                }
            )
        for _ in range(max(1, int(10 * f))):  # round-trip transaction loops
            ring = r.sample(p["orgs"], r.randrange(3, 5))
            amount = round(r.uniform(50_000, 500_000), 2)
            txs = []
            for i, payer in enumerate(ring):
                payee = ring[(i + 1) % len(ring)]
                tid = self.next_id("T")
                self.w.kinds[tid] = "Transaction"
                when = datetime(2023, 1, 1) + timedelta(days=r.randrange(300))
                self.emit(
                    "transactions",
                    tid,
                    f"TX-{len(self.records) + 1:07d}",
                    {
                        "amount": round(amount * r.uniform(0.99, 1.01), 2),
                        "currency": "EUR",
                        "occurred_at": _iso(when),
                        "reference": f"INV{r.randrange(10**6, 10**7)}",
                        "channel": "wire",
                    },
                )
                self.rel(ops, "ASSOCIATED_WITH", payer, tid, role="payer", conflict=False)
                self.rel(ops, "ASSOCIATED_WITH", tid, payee, role="payee", conflict=False)
                txs.append(tid)
            self.w.planted_anomalies.append(
                {
                    "type": "transaction_round_trip",
                    "truth_ids": ring + txs,
                    "description": f"{len(ring)}-party circular payment of ≈{amount:,.0f} EUR",
                }
            )

    # --------------------------------------------------------------- documents
    def gen_documents(self) -> None:
        r, cfg, p = self.rng, self.cfg, self._pools
        T = [
            "{o1} was reported to have signed a supply agreement with {o2} following a meeting attended by {p1} in {l}.",
            "An audit of {o1} noted that {p1} and {p2} held signing authority; the registered office is in {l}.",
            "Shipment records show {o1} delayed deliveries to {o2} at {l}. {p1} was named as the contact.",
            "{p1} is listed as a director of {o1}. Separately, {o2} reported an outage affecting operations in {l}.",
            "Correspondence between {p1} and {p2} refers to payments made by {o1} via {o2}.",
        ]
        for i in range(cfg.n_documents):
            o1, o2 = (self.biased(p["orgs"]), r.choice(p["orgs"]))
            p1, p2 = (self.biased(p["persons"]), r.choice(p["persons"]))
            loc = r.choice(p["locs"])
            names = {
                "o1": self._org_text(o1),
                "o2": self._org_text(o2),
                "p1": self._person_text(p1),
                "p2": self._person_text(p2),
                "l": self.true[loc]["city"][0],
            }
            when = datetime(2015, 1, 1) + timedelta(days=r.randrange(3650))
            did = f"DOC-{i + 1:06d}"
            tpl = r.choice(T)
            text = tpl.format(**names)
            self.w.sources.setdefault("documents", []).append(
                {
                    "record_id": did,
                    "title": f"Report {when:%Y}-{r.randrange(1000, 9999)}",
                    "published_at": _iso(when),
                    "language": "en",
                    "text": text,
                }
            )
            slots = {"o1": o1, "o2": o2, "p1": p1, "p2": p2, "l": loc}
            self.w.doc_mentions[did] = sorted({tid for slot, tid in slots.items() if "{" + slot + "}" in tpl})

    def _org_text(self, tid: str) -> str:
        t = self.true[tid]
        return org_name_variant(t["name"], self.rng) if self.rng.random() < 0.25 else t["name"]

    def _person_text(self, tid: str) -> str:
        t = self.true[tid]
        return (
            person_name_variant(t["first"], t["mid"], t["last"], self.rng)
            if self.rng.random() < 0.3
            else f"{t['first']} {t['last']}"
        )


def generate(config: SynthConfig | None = None) -> SynthWorld:
    b = _Builder(config or SynthConfig())
    b.gen_locations()
    b.gen_persons()
    b.gen_orgs()
    b.gen_infra_assets_events_tx()
    b.gen_relationships()
    b.plant_anomalies()
    b.gen_documents()
    return b.w
