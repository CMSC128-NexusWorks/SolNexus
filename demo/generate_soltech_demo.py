#!/usr/bin/env python3
"""Generate the synthetic six-month SolTech dataset for the final-presentation demo (SNX-67, decision D6).

    python demo/generate_soltech_demo.py            # (re)write both files
    python demo/generate_soltech_demo.py --check    # exit 1 if the committed files are not what this script makes

Two files come out, and both are committed so the demo needs no generation step:

1. `data-ingestion/.../datasets/soltech_demo.json`: a mock Google mailbox and calendar (the mock server's dataset
   format, mock_dataset.py) with about 150 leads over 26 weeks: Calendly demo bookings, email inquiries (some in
   Taglish) and SolTech outreach, every reply, proposal, nudge, win and loss, plus the noise a real sales inbox has.
2. `demo/soltech_demo_history.json`: what SolTech staff did in the dashboard over the same months (confirm a clinic's
   name, move its status, close it as won or lost), each with its historical time and the source ids it rests on.
   `python -m app.demo_history` replays it through the API's real write functions (api/app/demo_history.py).

Everything is synthetic: invented clinics and people, `example.test` addresses, `0917 000 0xxx` numbers. Nothing here
comes from SolTech's real leads, and the presentation labels the data "illustrative synthetic data".

The story is designed, not discovered, and the demo says so:
- Weeks 1-13 SolTech replies slowly (median around 7 business hours); weeks 14-26 fast (around 1.3 hours).
- The chance to win depends on how fast the first reply came, so "Speed wins deals" has a real effect to show.
- Leads keep arriving in the last weeks and some first contacts there were missed, so at the anchor they wait on
  SolTech past the target and "Leads waiting on us" is not empty.

Determinism: one seeded random.Random and a fixed anchor, so the output is byte-identical on every run. CI runs
`--check` so a change to this script without regenerating the files fails the build.

Times: the anchor is a fixed date. The mock moves the whole dataset forward by whole weeks at startup
(MOCK_TIME_SHIFT=whole_weeks), so nothing in a subject or body may contain a date; weekday words are fine because a
whole-week shift keeps weekdays.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "data-ingestion/google-workspace/google-workspace-mock-server/datasets/soltech_demo.json"
HISTORY_PATH = ROOT / "demo/soltech_demo_history.json"

SEED = 20261208
# A Tuesday, 08:00 Manila: the end of the generated history. Leads after it simply have not happened yet.
DEFAULT_ANCHOR = datetime(2026, 12, 8, 8, 0, tzinfo=timezone(timedelta(hours=8)))
WEEKS = 26
# The week the reply-speed improvement starts (0-based): weeks 0-12 slow, 13-25 fast.
FAST_FROM_WEEK = 13

# Asia/Manila has no daylight saving, so a fixed offset is exact and needs no tz database.
MANILA = timezone(timedelta(hours=8))
TZ_NAME = "Asia/Manila"
# Business hours as gold measures them (dbt vars business_day_start_hour/end_hour/last_isodow): Mon-Sat 08:00-18:00.
OPEN_HOUR, CLOSE_HOUR, LAST_ISODOW = 8, 18, 6
BUSINESS_DAY = 10 * 3600

MAILBOX = "sales@soltech.example.test"
SOLTECH = f"SolTech <{MAILBOX}>"
DEMO_LINK = "https://calendly.example.test/soltech-sales/demo"


# --- invented names and places ------------------------------------------------------------------------------------

# Filipino words used as clinic name stems. Combined with a clinic type they make invented names; the addresses are
# all on example.test, so none can reach or impersonate a real clinic.
NAME_STEMS = [
    "Bayanihan", "Malaya", "Kalinga", "Liwayway", "Mabuhay", "Sampaguita", "Dalisay", "Masagana", "Tahanan",
    "Sinag", "Hiraya", "Silangan", "Luntian", "Marikit", "Batis", "Talampas", "Habagat", "Amihan", "Banaag",
    "Pinagpala", "Ligaya", "Biyaya", "Tagumpay", "Diwa", "Lakan", "Mayumi", "Kaagapay", "Lingap", "Alon", "Bituin",
    "Dagohoy", "Himig", "Kawayan", "Narra", "Molave", "Ilaw", "Gabay", "Pag-asa", "Bukang", "Tala",
]
# (type key, name suffix, how the sender describes it, typical doctor counts)
CLINIC_TYPES = [
    ("family", "Family Clinic", "family clinic", (1, 3)),
    ("dental", "Dental Care", "dental clinic", (1, 2)),
    ("pediatric", "Pediatrics", "pediatric clinic", (1, 3)),
    ("obgyn", "Women's Clinic", "OB-GYN clinic", (1, 2)),
    ("derma", "Skin Clinic", "dermatology clinic", (1, 2)),
    ("diagnostic", "Diagnostic Center", "diagnostic center", (2, 6)),
    ("multi", "Multi-Specialty Clinic", "multi-specialty clinic", (4, 12)),
    ("hospital", "Community Hospital", "small hospital", (8, 20)),
]
# Real towns and provinces: geography only, no person or business data.
PLACES = [
    ("Imus", "Cavite"), ("Dasmarinas", "Cavite"), ("Calamba", "Laguna"), ("San Pablo", "Laguna"),
    ("Lipa", "Batangas"), ("Antipolo", "Rizal"), ("Malolos", "Bulacan"), ("San Fernando", "Pampanga"),
    ("Tarlac City", "Tarlac"), ("Dagupan", "Pangasinan"), ("Baguio", "Benguet"), ("Naga", "Camarines Sur"),
    ("Legazpi", "Albay"), ("Iloilo City", "Iloilo"), ("Bacolod", "Negros Occidental"), ("Mandaue", "Cebu"),
    ("Tagbilaran", "Bohol"), ("Tacloban", "Leyte"), ("Cagayan de Oro", "Misamis Oriental"), ("Davao City", "Davao del Sur"),
    ("General Santos", "South Cotabato"), ("Zamboanga City", "Zamboanga del Sur"), ("Puerto Princesa", "Palawan"),
    ("Tuguegarao", "Cagayan"), ("Laoag", "Ilocos Norte"), ("Butuan", "Agusan del Norte"), ("Koronadal", "South Cotabato"),
    ("Ormoc", "Leyte"), ("Roxas", "Capiz"), ("Calapan", "Oriental Mindoro"),
]
FIRST_NAMES = [
    "Maria", "Jose", "Ana", "Carlo", "Liza", "Ramon", "Grace", "Paolo", "Joy", "Mark", "Kristine", "Dennis", "Rowena",
    "Arnel", "Cecilia", "Jerome", "Divina", "Noel", "Abigail", "Rafael", "Tess", "Edwin", "Marites", "Ryan", "Sheila",
    "Allan", "Bea", "Gilbert", "Irene", "Jun", "Lorna", "Miguel", "Nina", "Oscar", "Pia", "Rey", "Susan", "Vince",
]
LAST_NAMES = [
    "Santos", "Reyes", "Cruz", "Bautista", "Ocampo", "Garcia", "Mendoza", "Torres", "Tomas", "Andrada", "Castillo",
    "Flores", "Villanueva", "Ramos", "Navarro", "Aquino", "Dizon", "Salazar", "Pascual", "Mercado", "Gonzales",
    "Lopez", "Manalo", "Rivera", "Soriano", "Valdez", "Medina", "Aguilar", "Domingo", "Lim", "Tan", "Uy", "Yap",
]


# --- conversation templates (no dates anywhere: the mock shifts the data by whole weeks) ---------------------------

# First contact by email: (topic, subject, body). {kind} {town} {province} {doctors} {patients} {first}
FIRST_CONTACTS = [
    ("pricing", "Inquiry about YAKAP EMR",
     "Good day! We're a small {kind} in {town} with {doctors} doctor(s). How much is your EMR per year, and can it do "
     "PhilHealth YAKAP e-filing?\n\nThank you,\n{first}"),
    ("pricing", "Price for EMR",
     "Hi SolTech, how much is the yearly plan for around {patients} patients a month? We're still on paper charts.\n\n"
     "{first}"),
    ("migration", "Question about eKonsulta import",
     "Hello, we currently use eKonsulta. Can we import our existing patient records into your system, and how long "
     "does the migration take?\n\nRegards,\n{first}"),
    ("training", "EMR for our clinic in {town}",
     "Good morning. Our {kind} is looking for an EMR before the next PhilHealth tranche. Do you train the staff, and "
     "is training included in the price?\n\n{first}"),
    ("offline", "Does your EMR work offline?",
     "Our internet in {town} drops often during clinic hours. Does your EMR keep working offline and sync later?\n\n"
     "Thanks,\n{first}"),
    ("multi", "Two branches, one account?",
     "We have two branches in {province}. Can one account cover both, with separate reports per branch?\n\n{first}"),
    ("demo", "Request for a demo",
     "Can we schedule a demo this week? Our {doctors} doctor(s) want to see the charting screen before we decide.\n\n"
     "{first}"),
    ("tranche", "Referral from a colleague",
     "A colleague who uses SolTech recommended you. We need help with our YAKAP Tranche 1 and 2 submissions. Can you "
     "walk us through how it works?\n\n{first}"),
    ("privacy", "Data privacy question",
     "Before we sign up: where is patient data stored, and is your system compliant with the Data Privacy Act?\n\n"
     "{first}"),
    ("switch", "Switching from our current EMR",
     "We're unhappy with our current EMR's support. How hard is it to switch to yours, and can you move our data?\n\n"
     "{first}"),
    ("labs", "Lab results online",
     "We'd like our lab results to be available online to our referring doctors. Does your system support that?\n\n"
     "{first}"),
    ("pricing", "Quotation request",
     "Please send a quotation for {doctors} doctor(s) and two front desk staff. We're a {kind} in {town}.\n\n{first}"),
    ("pricing", "Magkano po ang EMR ninyo?",
     "Hello po! Small {kind} po kami sa {town}, {doctors} doctor. Magkano po ang yearly plan at kasama na po ba ang "
     "training? Salamat po.\n\n{first}"),
    ("tranche", "Tanong po about YAKAP",
     "Good day po. Pwede po bang gamitin ang system ninyo para sa YAKAP e-filing? Medyo nalilito po kami sa Tranche "
     "2.\n\n{first}"),
    ("demo", "Inquiry po",
     "Hi po, nakita po namin kayo sa Facebook. May demo po ba kayo ngayong linggo? Gusto po sana namin makita bago "
     "kami mag-decide.\n\n{first}"),
    ("offline", "Offline po ba?",
     "Madalas po mawalan ng internet dito sa {town}. Gumagana po ba offline ang EMR ninyo?\n\n{first}"),
]
# SolTech's answer per topic, used in the first reply.
ANSWERS = {
    "pricing": "Our plans are one fixed yearly subscription by patient count; a single clinic with up to 2,500 "
    "patients is on the Basic plan, and onboarding and training are free.",
    "migration": "Yes, we bulk-import your patients and active empanelments from eKonsulta; most clinics are migrated "
    "within a week.",
    "training": "Training is free and included: we train your front desk and doctors during onboarding.",
    "offline": "Yes. Charting keeps working when the internet drops, and everything syncs once you are back online.",
    "multi": "Yes, one account covers several branches, with reports per branch and for the whole group.",
    "demo": "Of course, we'd be happy to show you.",
    "tranche": "Yes, YAKAP e-filing is built in, and we help you track Tranche 1 and 2 requirements per patient.",
    "privacy": "Patient data is encrypted and stored in the Philippines, and we follow the Data Privacy Act.",
    "switch": "Switching is common; we import your records and run both systems side by side for a week.",
    "labs": "Yes, results can be released to referring doctors through their own accounts.",
}
SALES_REPS = ["Mika", "Paolo", "Jessa"]

FOLLOW_UP_QUESTIONS = [
    "Can you also send the price list?",
    "Is there a discount if we pay for two years?",
    "How long does onboarding usually take?",
    "Can our secretary use it on a tablet?",
    "Do you have support on weekends?",
    "Will it work with our old laptop?",
]
OBJECTION_LINES = {
    "price": "To be honest the price is a bit high for a clinic our size.",
    "internet": "Our main worry is the internet here, it drops almost every afternoon.",
    "migration": "We have years of paper charts; we're not sure how we'd move them.",
    "approval": "I need to discuss this with the other doctors first.",
    "timing": "We might wait until after the next PhilHealth deadline.",
}
LOST_REPLIES = {
    "price": ("Re: Proposal", "Thank you, but the price is above our budget for this year."),
    "chose_competitor": ("Re: Proposal", "Thank you for your time. We've decided to go with another provider that our "
                         "network already uses."),
    "not_interested": ("Re: {subject}", "We'll stay with our paper records for now. Thank you for your time."),
    "other": ("Re: Proposal", "Our clinic is relocating, so we're putting the EMR on hold for now. We'll reach out "
              "again once we've moved."),
}
TAGLISH_LOST = {
    "price": "Salamat po, pero medyo lampas po sa budget namin ngayong taon.",
    "not_interested": "Salamat po, pero sa papel muna po kami for now.",
}


# --- small helpers -------------------------------------------------------------------------------------------------


def next_open(moment: datetime) -> datetime:
    """The first business moment at or after `moment` (Mon-Sat 08:00-18:00 Manila)."""
    moment = moment.astimezone(MANILA)
    while True:
        if moment.isoweekday() > LAST_ISODOW or moment.hour >= CLOSE_HOUR:
            moment = (moment + timedelta(days=1)).replace(hour=OPEN_HOUR, minute=0, second=0, microsecond=0)
        elif moment.hour < OPEN_HOUR:
            moment = moment.replace(hour=OPEN_HOUR, minute=0, second=0, microsecond=0)
        else:
            return moment


def add_business_seconds(start: datetime, seconds: float) -> datetime:
    """`start` plus `seconds` of business time: the same clock gold's business_seconds_between measures with."""
    moment, remaining = next_open(start), seconds
    while True:
        closing = moment.replace(hour=CLOSE_HOUR, minute=0, second=0, microsecond=0)
        available = (closing - moment).total_seconds()
        if remaining <= available:
            return moment + timedelta(seconds=remaining)
        remaining -= available
        moment = next_open(closing)


def iso(moment: datetime) -> str:
    """A Manila timestamp to the second, with its offset (the dataset requires one)."""
    return moment.astimezone(MANILA).replace(microsecond=0).isoformat()


def slugify(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


@dataclass
class Lead:
    """One prospect's whole journey, as planned before cutting it at the anchor."""

    number: int
    week: int
    channel: str  # calendly | email | outreach
    clinic_name: str
    kind: str
    type_key: str
    town: str
    province: str
    first: str
    last: str
    title: str
    email: str
    phone: str
    doctors: int
    patients: int
    taglish: bool
    thread: str
    messages: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)
    confirmed: bool = False
    outcome: str | None = None
    # When staff confirm the clinic's name; status actions are never earlier (a clinic row must exist to edit).
    confirm_at: datetime | None = None

    @property
    def key(self) -> str:
        return f"L{self.number:03d}"

    @property
    def display(self) -> str:
        return f"{self.title}{self.first} {self.last}"

    @property
    def address(self) -> str:
        return f"{self.display} <{self.email}>"


class Generator:
    """Builds the dataset and history. All randomness goes through self.rng, in a fixed order, for determinism."""

    def __init__(self, anchor: datetime) -> None:
        self.anchor = anchor.astimezone(MANILA)
        self.start = self.anchor - timedelta(weeks=WEEKS)
        self.rng = random.Random(SEED)
        self.leads: list[Lead] = []
        self.noise: list[dict] = []
        self.calendar_noise: list[dict] = []
        self.used_names: set[str] = set()
        self.action_count = 0
        self.message_count = 0

    # --- people and clinics ---

    def new_lead(self, number: int, week: int, channel: str) -> Lead:
        rng = self.rng
        while True:
            type_key, suffix, kind, doctors_range = rng.choice(CLINIC_TYPES)
            clinic_name = f"{rng.choice(NAME_STEMS)} {suffix}"
            if clinic_name not in self.used_names:
                self.used_names.add(clinic_name)
                break
        town, province = rng.choice(PLACES)
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        title = "Dr. " if rng.random() < 0.55 else ""
        # Half write from the clinic's own domain, half from a personal mailbox: both are common for small clinics.
        if rng.random() < 0.5:
            email = f"{rng.choice(['admin', 'info', slugify(first)])}@{slugify(clinic_name)}.example.test"
        else:
            email = f"{slugify(first)}.{slugify(last)}{number}@mail.example.test"
        doctors = rng.randint(*doctors_range)
        return Lead(
            number=number, week=week, channel=channel, clinic_name=clinic_name, kind=kind, type_key=type_key,
            town=town, province=province, first=first, last=last, title=title, email=email,
            phone=f"0917 000 0{number:03d}", doctors=doctors, patients=doctors * rng.randint(250, 600),
            taglish=channel != "calendly" and rng.random() < 0.25, thread=f"dthr-{number:03d}",
        )

    # --- timing ---

    def inbound_time(self, day_start: datetime) -> datetime:
        """When a prospect writes: mostly weekday business hours with a Monday-Tuesday morning peak, some evenings
        and weekends (that is what the "When customers write" heatmap shows)."""
        rng = self.rng
        weekday = rng.choices(range(7), weights=[22, 18, 15, 14, 13, 10, 8])[0]
        hour = rng.choices(
            [7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22],
            weights=[2, 6, 12, 12, 9, 5, 7, 8, 7, 6, 4, 3, 4, 4, 3, 1],
        )[0]
        return day_start + timedelta(days=weekday, hours=hour, minutes=rng.randint(0, 59))

    def reply_delay(self, week: int) -> float:
        """SolTech's reply time in business seconds. The designed story: slow before FAST_FROM_WEEK, fast after."""
        rng = self.rng
        buckets = [(0.15, 1), (1, 4), (4, 10), (10, 26)]
        weights = [8, 22, 40, 30] if week < FAST_FROM_WEEK else [46, 40, 11, 3]
        low, high = rng.choices(buckets, weights=weights)[0]
        return rng.uniform(low, high) * 3600

    def human_delay(self, low_hours: float, high_hours: float) -> timedelta:
        """A prospect's delay: any time of day, people answer from home in the evening too."""
        return timedelta(hours=self.rng.uniform(low_hours, high_hours))

    def demo_slot(self, after: datetime) -> datetime:
        """A Calendly slot 1-6 days after booking, at one of SolTech's demo times, on a business day."""
        rng = self.rng
        day = (after + timedelta(days=rng.randint(1, 6))).replace(minute=0, second=0, microsecond=0)
        while day.isoweekday() > 5:  # demos run Monday to Friday
            day += timedelta(days=1)
        hour, minute = rng.choice([(9, 0), (10, 0), (11, 0), (14, 0), (15, 30), (16, 0)])
        return day.replace(hour=hour, minute=minute)

    # --- writing evidence ---

    def message(self, lead: Lead, when: datetime, direction: str, subject: str, body: str) -> str:
        """Add one email to the lead's thread; returns its message id."""
        self.message_count += 1
        message_id = f"dm-{lead.number:03d}-{len(lead.messages) + 1:02d}"
        previous = lead.messages[-1]["id"] if lead.messages else None
        inbound = direction == "inbound"
        lead.messages.append({
            "id": message_id,
            "thread_id": lead.thread,
            "labels": ["INBOX"] if inbound else ["SENT"],
            "sent_at": iso(when),
            "sender": lead.address if inbound else SOLTECH,
            "to": [SOLTECH] if inbound else [lead.address],
            "subject": subject,
            "body": body,
            **({"in_reply_to": previous} if previous else {}),
            "_at": when,
        })
        return message_id

    def booking(self, lead: Lead, booked_at: datetime, starts: datetime, suffix: str = "demo",
                cancelled_at: datetime | None = None) -> str:
        """A Calendly demo booking with SolTech's form answers, in the layout the master's parser reads."""
        event_id = f"devt-{lead.number:03d}-{suffix}"
        slug = f"{slugify(lead.last)}-{lead.number:03d}-{suffix}"
        description = (
            "Event Name: 30 Minute Meeting\n\nLocation: This is a Google Meet web conference.\n"
            f"https://meet.example.test/sol-{slug}\n\nInvitee: {lead.first} {lead.last}\n"
            f"Invitee Email: {lead.email}\n\nClinic/Hospital Name: {lead.clinic_name}\n"
            f"Cellphone/Contact Number: {lead.phone}\n\nNeed to make changes to this event?\n"
            f"Cancel: https://calendly.example.test/cancellations/{slug}\n"
            f"Reschedule: https://calendly.example.test/reschedulings/{slug}\n\nPowered by Calendly.com"
        )
        lead.events.append({
            "id": event_id,
            "summary": f"30 Minute Meeting between SolTech Sales and {lead.first} {lead.last}",
            "description": description,
            "organizer": MAILBOX,
            "attendees": [
                {"email": MAILBOX, "response_status": "accepted"},
                {"email": lead.email, "response_status": "accepted"},
            ],
            "start": {"date_time": starts.replace(tzinfo=None).isoformat(), "time_zone": TZ_NAME},
            "end": {"date_time": (starts + timedelta(minutes=30)).replace(tzinfo=None).isoformat(), "time_zone": TZ_NAME},
            "booked_at": iso(booked_at),
            **({"cancelled_at": iso(cancelled_at)} if cancelled_at else {}),
            "_at": booked_at,
            "_starts": starts,
            "_cancelled": cancelled_at,
        })
        return event_id

    def onboarding(self, lead: Lead, booked_at: datetime) -> None:
        """A won clinic's onboarding visit: a staff-created meeting, not a Calendly booking."""
        starts = next_open(booked_at + timedelta(days=self.rng.randint(5, 10))).replace(hour=9, minute=0)
        lead.events.append({
            "id": f"devt-{lead.number:03d}-onboarding",
            "summary": f"Onboarding and staff training: {lead.clinic_name}",
            "description": "Account setup, record import and training for the front desk and doctors.",
            "organizer": MAILBOX,
            "attendees": [
                {"email": MAILBOX, "response_status": "accepted"},
                {"email": "onboarding@soltech.example.test", "response_status": "accepted"},
                {"email": lead.email, "response_status": "accepted"},
            ],
            "start": {"date_time": starts.replace(tzinfo=None).isoformat(), "time_zone": TZ_NAME},
            "end": {"date_time": starts.replace(hour=16, tzinfo=None).isoformat(), "time_zone": TZ_NAME},
            "booked_at": iso(booked_at),
            "_at": booked_at,
            "_starts": starts,
            "_cancelled": None,
        })

    def action(self, lead: Lead, when: datetime, kind: str, note: str, **fields: object) -> None:
        """One staff action in the dashboard, replayed later by app.demo_history at its historical time.

        Status changes edit the clinic row, which exists only once its name is confirmed, so one planned before the
        confirmation (staff saw the booking first) is moved to just after it.
        """
        if kind == "confirm":
            lead.confirm_at = when
        elif kind == "status" and lead.confirm_at is not None and when <= lead.confirm_at:
            when = lead.confirm_at + timedelta(minutes=1)
        lead.actions.append({"lead": lead.key, "at": when, "kind": kind, "note": note, **fields})

    # --- journeys ---

    def win_probability(self, lead: Lead, first_reply_seconds: float | None) -> float:
        """The designed effect: faster first replies win more often. Calendly leads are warmer than cold email."""
        if first_reply_seconds is None:
            return 0.0
        hours = first_reply_seconds / 3600
        base = 0.46 if hours < 1 else 0.33 if hours < 4 else 0.2 if hours <= 10 else 0.1
        return min(0.9, base * {"calendly": 1.15, "email": 0.85, "outreach": 0.7}[lead.channel])

    def run_lead(self, lead: Lead, first_touch: datetime) -> None:
        """Plan the whole journey in time order. Anything after the anchor is dropped later, which leaves the newest
        leads open, and some of them waiting on SolTech's reply."""
        rng = self.rng
        week = lead.week
        sign = f"{lead.title}{lead.first} {lead.last}" if not lead.taglish else f"{lead.first}"
        rep = rng.choice(SALES_REPS)
        subject = ""

        if lead.channel == "outreach":
            subject = f"A YAKAP EMR for {lead.clinic_name}"
            self.message(lead, first_touch, "outbound", subject,
                         f"Hello {lead.clinic_name} team,\n\nSolTech helps {lead.kind}s in {lead.province} file "
                         f"PhilHealth YAKAP claims and keep charts online, even when the internet drops. Would a free "
                         f"30-minute demo be useful?\n\n{rep}, SolTech Sales")
            if rng.random() < 0.35:
                return  # most cold outreach is never answered; no inquiry, no journey
            first_touch = first_touch + self.human_delay(6, 96)
            inbound_id = self.message(lead, first_touch, "inbound", f"Re: {subject}",
                                      f"Hi, thanks for reaching out. {rng.choice(FOLLOW_UP_QUESTIONS)}\n\n{sign}")
            subject = f"Re: {subject}"
        elif lead.channel == "email":
            topic, subject, body = rng.choice(
                [t for t in FIRST_CONTACTS if (" po" in t[2]) == lead.taglish] or FIRST_CONTACTS
            )
            fields = dict(kind=lead.kind, town=lead.town, province=lead.province, doctors=lead.doctors,
                          patients=lead.patients // 12, first=sign)
            subject = subject.format(**fields)
            inbound_id = self.message(lead, first_touch, "inbound", subject, body.format(**fields))
            subject = f"Re: {subject}"
        else:
            inbound_id = None

        # 1. SolTech's first reply: the "speed to lead" every chart is about.
        first_delay = self.reply_delay(week)
        if week >= WEEKS - 2 and rng.random() < 0.35:
            # A dropped ball: in the last two weeks some first contacts are simply missed, so at the anchor they wait
            # on SolTech past the target. Without them "Leads waiting on us" would be nearly empty, because fast
            # replies in the second half leave almost nothing unanswered.
            first_delay = 40 * BUSINESS_DAY
        first_reply_at = add_business_seconds(first_touch, first_delay)
        will_win = rng.random() < self.win_probability(lead, first_delay)
        lead.outcome = "won" if will_win else None

        if lead.channel == "calendly":
            # The booking is the first touch. Calendly leads are planned to hold their demo unless they drop out.
            starts = self.demo_slot(first_touch)
            booking_id = self.booking(lead, first_touch, starts)
            subject = "Your SolTech demo"
            question_id = self.message(
                lead, first_reply_at, "outbound", subject,
                f"Hi {lead.first},\n\nThank you for booking a demo for {lead.clinic_name}! To make the 30 minutes "
                f"useful: how many doctors and patients per day do you have, and are you on paper or another EMR?\n\n"
                f"See you on {starts.strftime('%A')},\n{rep}, SolTech Sales")
            subject = f"Re: {subject}"
            # Staff review the booking form, which names the clinic, and confirm it as the clinic's name (SNX-74).
            confirm_at = add_business_seconds(first_touch, rng.uniform(0.3, 6) * 3600)
            self.action(lead, confirm_at, "confirm", "Clinic name from the booking form",
                        clinic_name=lead.clinic_name, evidence={"booking": booking_id})
            self.action(lead, confirm_at + timedelta(minutes=2), "status", "Demo booked", status_code="awaiting_demo",
                        next_action_date=starts.date().isoformat())
            if rng.random() < 0.6:
                self.message(lead, first_reply_at + self.human_delay(1, 30), "inbound", subject,
                             f"{lead.doctors} doctor(s), around {lead.patients // 300 + 5} patients a day. We're "
                             f"{rng.choice(['still on paper charts', 'using eKonsulta only', 'on another EMR'])}.\n\n"
                             f"{sign}")
            demo_at = starts
        else:
            answer = ANSWERS.get(rng.choice(list(ANSWERS)), ANSWERS["demo"])
            question_id = self.message(
                lead, first_reply_at, "outbound", subject,
                f"Hi {lead.first},\n\nThank you for reaching out! {answer}\n\nMay we know the name of your clinic and "
                f"how many doctors will use the system? You can also book a free 30-minute demo here: {DEMO_LINK}\n\n"
                f"{rep}, SolTech Sales")
            replies = rng.random() < (0.92 if will_win else 0.6)
            if not replies:
                self.ghost(lead, first_reply_at, subject, confirmed=False, rep=rep)
                return
            reply_at = first_reply_at + self.human_delay(1, 40)
            name_line = (f"{lead.clinic_name} po, sa {lead.town}. {lead.doctors} doctor po kami."
                         if lead.taglish else
                         f"We're {lead.clinic_name} in {lead.town}, with {lead.doctors} doctor(s).")
            extra = rng.choice(FOLLOW_UP_QUESTIONS) if rng.random() < 0.5 else ""
            reply_id = self.message(lead, reply_at, "inbound", subject, f"{name_line} {extra}\n\n{sign}".replace(" \n", "\n"))
            # Staff confirm the clinic's name from SolTech's question and the lead's later answer (FR-22).
            confirm_at = add_business_seconds(reply_at, rng.uniform(0.2, 5) * 3600)
            self.action(lead, confirm_at, "confirm", "Clinic name from the lead's reply", clinic_name=lead.clinic_name,
                        evidence={"question": question_id, "reply": reply_id})
            answer_at = add_business_seconds(reply_at, self.reply_delay(week))
            self.message(lead, answer_at, "outbound", subject,
                         f"Thank you, {lead.first}! {self.rng.choice(list(ANSWERS.values()))} Would you like to see it "
                         f"in a free demo? Pick any time here: {DEMO_LINK}\n\n{rep}, SolTech Sales")
            self.action(lead, max(confirm_at, answer_at) + timedelta(minutes=3), "status", "Replied with details",
                        status_code="contacted")
            books = will_win or rng.random() < (0.45 if lead.channel == "email" else 0.3)
            if not books:
                if rng.random() < 0.35:
                    self.lose_with_reply(lead, answer_at + self.human_delay(24, 200), subject,
                                         rng.choice(["not_interested", "price"]), week, rep)
                else:
                    self.ghost(lead, answer_at, subject, confirmed=True, rep=rep)
                return
            booked_at = answer_at + self.human_delay(2, 72)
            starts = self.demo_slot(booked_at)
            cancelled_at = None
            if not will_win and rng.random() < 0.15:
                cancelled_at = booked_at + (starts - booked_at) * rng.uniform(0.3, 0.9)
            self.booking(lead, booked_at, starts, cancelled_at=cancelled_at)
            self.action(lead, add_business_seconds(booked_at, rng.uniform(0.2, 3) * 3600), "status", "Demo booked",
                        status_code="awaiting_demo", next_action_date=starts.date().isoformat())
            if cancelled_at is not None:
                if rng.random() < 0.5:
                    self.ghost(lead, cancelled_at, subject, confirmed=True, rep=rep)
                    return
                booked_at = cancelled_at + self.human_delay(4, 96)
                starts = self.demo_slot(booked_at)
                self.booking(lead, booked_at, starts, suffix="demo2")
            demo_at = starts

        # 2. The demo happens. Some prospects raise a concern right after it.
        proposal_at = add_business_seconds(demo_at + timedelta(minutes=30), rng.uniform(1, 8) * 3600)
        proposes = will_win or rng.random() < 0.55
        if not proposes:
            if rng.random() < 0.5:
                self.lose_with_reply(lead, demo_at + self.human_delay(24, 150), subject,
                                     rng.choice(["not_interested", "price", "chose_competitor"]), week, rep)
            else:
                self.ghost(lead, proposal_at, subject, confirmed=True, rep=rep)
            return
        self.message(lead, proposal_at, "outbound", f"Proposal: YAKAP EMR for {lead.clinic_name}",
                     f"Hi {lead.first},\n\nThank you for your time at the demo. Attached is our proposal for "
                     f"{lead.clinic_name}: the {'Basic' if lead.doctors <= 3 else 'Plus' if lead.doctors <= 8 else 'Enterprise'}"
                     f" plan, with free onboarding and staff training.\n\nHappy to answer any questions.\n\n{rep}, "
                     "SolTech Sales")
        subject = f"Re: Proposal: YAKAP EMR for {lead.clinic_name}"
        self.action(lead, proposal_at + timedelta(minutes=5), "status", "Proposal sent", status_code="proposal_sent",
                    next_action_date=(proposal_at + timedelta(days=5)).date().isoformat())
        after = proposal_at
        if rng.random() < 0.45:
            concern_at = proposal_at + self.human_delay(12, 96)
            line = OBJECTION_LINES[rng.choice(list(OBJECTION_LINES))]
            self.message(lead, concern_at, "inbound", subject, f"Thank you. {line}\n\n{sign}")
            after = add_business_seconds(concern_at, self.reply_delay(week))
            self.message(lead, after, "outbound", subject,
                         f"Thank you for telling us, {lead.first}. We can start with your doctors' accounts only and "
                         f"add the rest later, and we'll help you plan the move.\n\n{rep}, SolTech Sales")
        if will_win:
            yes_at = after + self.human_delay(24, 240)
            self.message(lead, yes_at, "inbound", subject,
                         ("Go na po kami! Ano po ang next steps?" if lead.taglish else
                          "We discussed it and we'd like to proceed. What are the next steps?") + f"\n\n{sign}")
            welcome_at = add_business_seconds(yes_at, self.reply_delay(week))
            self.message(lead, welcome_at, "outbound", subject,
                         f"Wonderful news, {lead.first}! Our onboarding team will set up {lead.clinic_name} and train "
                         f"your staff. We've sent an invitation for the onboarding day.\n\n{rep}, SolTech Sales")
            self.action(lead, welcome_at + timedelta(minutes=10), "status", "Signed", status_code="closed",
                        close_outcome="won")
            self.onboarding(lead, welcome_at + timedelta(minutes=15))
            return
        if rng.random() < 0.55:
            self.lose_with_reply(lead, after + self.human_delay(48, 300), subject,
                                 rng.choices(["price", "chose_competitor", "other"], weights=[5, 4, 1])[0], week, rep)
        else:
            self.ghost(lead, after, subject, confirmed=True, rep=rep)

    def ghost(self, lead: Lead, last_outbound: datetime, subject: str, *, confirmed: bool, rep: str) -> None:
        """The prospect goes quiet: two nudges, then staff close it as lost (no response). Unconfirmed inquiries
        close through the close-as-lost action, which needs no clinic name."""
        rng = self.rng
        first = add_business_seconds(last_outbound, rng.uniform(3, 5) * BUSINESS_DAY)
        self.message(lead, first, "outbound", subject,
                     f"Hi {lead.first}, just checking in. Happy to answer any questions or set up a quick call.\n\n"
                     f"{rep}, SolTech Sales")
        if confirmed:
            self.action(lead, first + timedelta(minutes=5), "status", "Waiting for their answer",
                        status_code="follow_up_needed", next_action_date=(first + timedelta(days=7)).date().isoformat())
        second = add_business_seconds(first, rng.uniform(5, 8) * BUSINESS_DAY)
        self.message(lead, second, "outbound", subject,
                     f"Hi {lead.first}, following up once more. If now isn't the right time, no problem at all.\n\n"
                     f"{rep}, SolTech Sales")
        close_at = add_business_seconds(second, rng.uniform(6, 12) * BUSINESS_DAY)
        if confirmed:
            self.action(lead, close_at, "status", "No answer after two follow-ups", status_code="closed",
                        close_outcome="lost", lost_reason="no_response")
        else:
            self.action(lead, close_at, "close_inquiry", "No answer after two follow-ups", lost_reason="no_response")
        lead.outcome = "lost"

    def lose_with_reply(self, lead: Lead, when: datetime, subject: str, reason: str, week: int, rep: str) -> None:
        """The prospect says no, with a reason; SolTech answers politely and staff close it as lost."""
        _, text = LOST_REPLIES[reason]
        if lead.taglish and reason in TAGLISH_LOST:
            text = TAGLISH_LOST[reason]
        self.message(lead, when, "inbound", subject, f"{text}\n\n{lead.first}")
        answer_at = add_business_seconds(when, self.reply_delay(week))
        self.message(lead, answer_at, "outbound", subject,
                     f"Understood, {lead.first}. Thank you for considering SolTech; our door is always open.\n\n"
                     f"{rep}, SolTech Sales")
        extra = {"reason_text": "Clinic relocating; EMR on hold"} if reason == "other" else {}
        self.action(lead, answer_at + timedelta(minutes=10), "status", "Closed after their reply", status_code="closed",
                    close_outcome="lost", lost_reason=reason, **extra)
        lead.outcome = "lost"

    # --- noise ---

    def add_noise(self) -> None:
        """What else lands in a sales inbox: newsletters, a vendor invoice, internal mail, Calendly notifications and
        spam. The master's selection skips all of it, so the demo shows selection working on realistic mail."""
        rng = self.rng
        for week in range(WEEKS):
            monday = self.start + timedelta(weeks=week)
            n = len(self.noise) + 1
            self.noise.append({
                "id": f"dn-{n:03d}", "thread_id": f"dnthr-{n:03d}", "labels": ["INBOX", "CATEGORY_PROMOTIONS"],
                "sent_at": iso(monday + timedelta(hours=7)),
                "sender": "ClinicOps PH Weekly <newsletter@clinicops-ph.example.test>", "to": [MAILBOX],
                "subject": "This week: clinic deadlines, supply deals and more",
                "body": "Your weekly roundup for clinic owners and managers.",
                "headers": {"List-Unsubscribe": "<mailto:unsubscribe@clinicops-ph.example.test>",
                            "List-Id": "ClinicOps PH Weekly <weekly.clinicops-ph.example.test>"},
            })
            if week % 4 == 0:
                n = len(self.noise) + 1
                self.noise.append({
                    "id": f"dn-{n:03d}", "thread_id": f"dnthr-{n:03d}", "labels": ["INBOX"],
                    "sent_at": iso(monday + timedelta(days=1, hours=9)),
                    "sender": "CloudHost Billing <billing@cloudhost-vendor.example.test>", "to": [MAILBOX],
                    "subject": "Your monthly invoice is ready", "body": "Your invoice is available in the portal.",
                })
            if week % 2 == 1:
                n = len(self.noise) + 1
                self.noise.append({
                    "id": f"dn-{n:03d}", "thread_id": f"dnthr-{n:03d}", "labels": ["INBOX"],
                    "sent_at": iso(monday + timedelta(days=2, hours=16)),
                    "sender": "SolTech Onboarding <onboarding@soltech.example.test>", "to": [MAILBOX],
                    "subject": "Internal: onboarding schedule for the coming weeks",
                    "body": "Here is the onboarding calendar; please tell us before booking new go-live dates.",
                })
            if week % 6 == 3:
                n = len(self.noise) + 1
                self.noise.append({
                    "id": f"dn-{n:03d}", "thread_id": f"dnthr-{n:03d}", "labels": ["SPAM"],
                    "sent_at": iso(monday + timedelta(days=3, hours=rng.randint(0, 23))),
                    "sender": "Accreditation Desk <noreply@accreditation-alerts.example.test>", "to": [MAILBOX],
                    "subject": "URGENT: your clinic accreditation will be suspended", "body": "Click here to verify.",
                })
        # A Calendly notification email for some bookings: automated, so selection skips it (the calendar has it).
        for lead in self.leads:
            for event in lead.events:
                if event["id"].endswith("demo") and self.rng.random() < 0.3:
                    n = len(self.noise) + 1
                    self.noise.append({
                        "id": f"dn-{n:03d}", "thread_id": f"dnthr-{n:03d}", "labels": ["INBOX", "CATEGORY_UPDATES"],
                        "sent_at": iso(event["_at"] + timedelta(minutes=1)),
                        "sender": "Calendly <notifications@calendly.example.test>", "to": [MAILBOX],
                        "subject": f"New Event: {lead.first} {lead.last} - 30 Minute Meeting",
                        "body": "A new event has been scheduled.", "headers": {"Auto-Submitted": "auto-generated"},
                        "_at": event["_at"] + timedelta(minutes=1),
                    })
        # Internal standup: a weekly series with no external attendee, which the master must not ingest.
        first_monday = next_open(self.start).replace(hour=8, minute=30)
        self.calendar_noise.append({
            "id": "devt-internal-standup", "summary": "Sales and onboarding standup",
            "description": "Internal only: pipeline review.", "organizer": MAILBOX,
            "attendees": [{"email": MAILBOX, "response_status": "accepted"},
                          {"email": "onboarding@soltech.example.test", "response_status": "accepted"}],
            "start": {"date_time": first_monday.replace(tzinfo=None).isoformat(), "time_zone": TZ_NAME},
            "end": {"date_time": (first_monday + timedelta(minutes=15)).replace(tzinfo=None).isoformat(),
                    "time_zone": TZ_NAME},
            "recurrence": f"RRULE:FREQ=WEEKLY;COUNT={WEEKS}",
            "booked_at": iso(self.start - timedelta(days=3)),
        })

    # --- the whole run ---

    def generate(self) -> None:
        rng = self.rng
        number = 0
        for week in range(WEEKS):
            # 4-8 new leads a week, growing mildly: the KPI tiles show "new leads" rising.
            count = max(3, round(4.6 + 2.6 * week / (WEEKS - 1) + rng.uniform(-1.4, 1.4)))
            week_start = self.start + timedelta(weeks=week)
            # inbound_time's weekday weights start on Monday.
            monday = (week_start - timedelta(days=week_start.weekday())).replace(hour=0, minute=0)
            for _ in range(count):
                number += 1
                channel = rng.choices(["calendly", "email", "outreach"], weights=[45, 45, 10])[0]
                lead = self.new_lead(number, week, channel)
                touch = self.inbound_time(monday)
                if channel == "outreach":
                    touch = next_open(touch)
                self.run_lead(lead, touch)
                self.leads.append(lead)
        self.cut_at_anchor()
        self.add_noise()

    def cut_at_anchor(self) -> None:
        """Drop everything planned after the anchor: those leads are still open, and an inbound message whose reply
        would come later is now waiting on SolTech. A booking made before the anchor stays even if its demo is later
        (an upcoming demo). A cancellation or action after the anchor has not happened yet."""
        for lead in self.leads:
            lead.messages = [m for m in lead.messages if m["_at"] <= self.anchor]
            lead.events = [e for e in lead.events if e["_at"] <= self.anchor]
            for event in lead.events:
                if event["_cancelled"] is not None and event["_cancelled"] > self.anchor:
                    del event["cancelled_at"]
                    event["_cancelled"] = None
            lead.actions = [a for a in lead.actions if a["at"] <= self.anchor]
            # Without its first touch a lead never started (e.g. booked after the anchor).
            closed = any(a.get("status_code") == "closed" or a["kind"] == "close_inquiry" for a in lead.actions)
            if not closed:
                lead.outcome = None
            lead.confirmed = any(a["kind"] == "confirm" for a in lead.actions)

    # --- output ---

    def dataset(self) -> dict:
        messages = [m for lead in self.leads for m in lead.messages] + self.noise
        messages.sort(key=lambda m: (m["sent_at"], m["id"]))
        events = [e for lead in self.leads for e in lead.events] + self.calendar_noise
        return {
            "description": (
                "Synthetic SolTech sales mailbox and calendar for the SNX-67 final-presentation demo: about 150 "
                "invented leads over 26 weeks (Calendly demo bookings, email inquiries, some in Taglish, and SolTech "
                "outreach), with replies, proposals, nudges, wins and losses, plus newsletter, vendor, internal, "
                "Calendly-notification and spam mail the master must skip. Generated by demo/generate_soltech_demo.py "
                "(do not edit by hand). Reply speed is slow in weeks 1-13 and fast in weeks 14-26 by design. Every "
                "person, clinic, address and link is invented (example.test)."
            ),
            "seeded_at": iso(self.anchor),
            "mailbox": {"address": MAILBOX, "first_history_id": 300000, "messages": [clean(m) for m in messages]},
            "calendar": {"calendar_id": MAILBOX, "owner": MAILBOX, "time_zone": TZ_NAME,
                         "events": [clean(e) for e in events]},
            "scripted_changes": [],
        }

    def history(self) -> dict:
        actions = sorted((a for lead in self.leads for a in lead.actions), key=lambda a: (a["at"], a["lead"]))
        counts = {
            "leads": sum(1 for lead in self.leads if lead.messages or lead.events),
            "journeys": sum(1 for lead in self.leads if journey_started(lead)),
            "won": sum(1 for lead in self.leads if lead.outcome == "won"),
            "lost": sum(1 for lead in self.leads if lead.outcome == "lost"),
            "messages": sum(len(lead.messages) for lead in self.leads) + len(self.noise),
            "meetings": sum(len(lead.events) for lead in self.leads),
            "actions": len(actions),
        }
        counts["open"] = counts["journeys"] - counts["won"] - counts["lost"]
        reference = min((m for lead in self.leads for m in lead.messages), key=lambda m: (m["_at"], m["id"]))
        return {
            "description": (
                "Synthetic staff actions for the SolTech demo dataset (soltech_demo.json), in time order. Replayed by "
                "`python -m app.demo_history` through the API's own write functions at their historical times. "
                "Generated by demo/generate_soltech_demo.py (do not edit by hand)."
            ),
            "anchor": iso(self.anchor),
            # The mock shifts the dataset by whole weeks; the replay measures that shift on this message in bronze.
            "clock_reference": {"message_id": reference["id"], "sent_at": reference["sent_at"]},
            "counts": counts,
            "leads": {
                lead.key: {"email": lead.email, "clinic_name": lead.clinic_name, "channel": lead.channel}
                for lead in self.leads if journey_started(lead)
            },
            "actions": [
                {"id": f"a{i:04d}", **{k: (iso(v) if isinstance(v, datetime) else v) for k, v in a.items()}}
                for i, a in enumerate(actions, start=1)
            ],
        }


def journey_started(lead: Lead) -> bool:
    """A lead is a journey once the prospect acted: an inbound email or a booking. Unanswered cold outreach is not."""
    return any(m["labels"] == ["INBOX"] for m in lead.messages) or bool(lead.events)


def clean(item: dict) -> dict:
    """Drop the generator's private keys (leading underscore) before writing."""
    return {k: v for k, v in item.items() if not k.startswith("_")}


def check_story(history: dict) -> list[str]:
    """The D6 ranges the demo relies on; a generator change that breaks the story fails here (and in CI's --check)."""
    counts = history["counts"]
    problems = []
    for name, low, high in [("journeys", 130, 175), ("messages", 800, 1300), ("meetings", 70, 160),
                            ("won", 20, 60), ("lost", 40, 110), ("open", 10, 50)]:
        if not low <= counts[name] <= high:
            problems.append(f"{name} = {counts[name]}, expected {low}-{high}")
    return problems


def render(data: dict) -> str:
    """JSON with one message, event or action per line: readable diffs without a 15,000-line file."""

    def lines(items: list) -> str:
        return ",\n".join("    " + json.dumps(item, ensure_ascii=False) for item in items)

    out = ["{"]
    keys = list(data)
    for index, key in enumerate(keys):
        comma = "," if index < len(keys) - 1 else ""
        value = data[key]
        if key in ("mailbox", "calendar"):
            inner = {k: v for k, v in value.items() if k not in ("messages", "events")}
            list_key = "messages" if key == "mailbox" else "events"
            head = json.dumps(inner, ensure_ascii=False)[:-1]
            out.append(f'  "{key}": {head}, "{list_key}": [\n{lines(value[list_key])}\n  ]}}{comma}')
        elif key == "actions":
            out.append(f'  "{key}": [\n{lines(value)}\n  ]{comma}')
        elif key == "leads":
            entries = ",\n".join(f"    {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in value.items())
            out.append(f'  "{key}": {{\n{entries}\n  }}{comma}')
        else:
            out.append(f'  "{key}": {json.dumps(value, ensure_ascii=False)}{comma}')
    out.append("}")
    return "\n".join(out) + "\n"


def build(anchor: datetime) -> tuple[str, str, list[str]]:
    generator = Generator(anchor)
    generator.generate()
    history = generator.history()
    return render(generator.dataset()), render(history), check_story(history)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if the committed files differ from the output")
    parser.add_argument("--anchor", type=date.fromisoformat, default=DEFAULT_ANCHOR.date(),
                        help="last day of the history (default 2026-12-08); changing it changes every file")
    args = parser.parse_args(argv)
    anchor = DEFAULT_ANCHOR.replace(year=args.anchor.year, month=args.anchor.month, day=args.anchor.day)
    dataset, history, problems = build(anchor)
    if problems:
        print("The generated story is outside the demo's ranges:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    if args.check:
        stale = [p for p, text in ((DATASET_PATH, dataset), (HISTORY_PATH, history))
                 if not p.exists() or p.read_text(encoding="utf-8") != text]
        if stale:
            print("Out of date: " + ", ".join(str(p.relative_to(ROOT)) for p in stale)
                  + "\nRun: python demo/generate_soltech_demo.py", file=sys.stderr)
            return 1
        print("Demo dataset and history are up to date.")
        return 0
    DATASET_PATH.write_text(dataset, encoding="utf-8")
    HISTORY_PATH.write_text(history, encoding="utf-8")
    print(f"Wrote {DATASET_PATH.relative_to(ROOT)} and {HISTORY_PATH.relative_to(ROOT)}")
    print(json.dumps(json.loads(history)["counts"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
