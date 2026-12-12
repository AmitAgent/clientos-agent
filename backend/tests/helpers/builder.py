"""Doubles for builder tests (6B-6P): hand-written model replies for each builder agent, for a
school and a YouTube channel, answered by prompt. ``builder_llm(SCHOOL_REPLIES)`` is a fake LLM that
replies to whichever builder prompt it receives.

The replies are written the way a careful model would answer the prompts; they exist to exercise
the post-checks and the pipeline, not to stand for real model quality (6P measures that with a
real model).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from typing import Any

from app.integrations.llm.base import Message
from app.integrations.llm.fake import FakeLLMClient

# The first words of each prompt's system message identify the agent.
MARKERS = {
    "workflows": "You map how an organization works",
    "inefficiencies": "You look for inefficiencies",
    "opportunities": "You propose software and automation opportunities",
    "blueprint": "You design a software solution",
    "automation": "You redesign an organization's workflows",
    "proposal": "You write the narrative parts",
    "judge": "You review a business proposal",
    "first_touch": "You write the first message a small software company sends",
    "classify": "You sort replies a small software company receives",
    "summary": "You keep the notes for a sales conversation",
    "reply": "You draft replies for a small software company",
    "qualify": "You decide whether the owner of a small software company must personally step in",
    "handover": "You brief the owner of a small software company",
}


def agent_of(messages: Sequence[Message]) -> str | None:
    text = "\n".join(m.content for m in messages if m.role == "system")
    for agent, marker in MARKERS.items():
        if marker in text:
            return agent
    return None


def number_of(title: str, prompt: str) -> int:
    """The number a prompt gives the item titled ``title`` (lines like ``3. [..] Title: ...``)."""
    pattern = rf"^\s*(\d+)\. (?:\[[^\]]*\] )?{re.escape(title)}\b"
    match = re.search(pattern, prompt, re.MULTILINE)
    return int(match.group(1)) if match else 999


def resolve(value: Any, prompt: str) -> Any:
    """Replace ``"@Title"`` references with the number the prompt gives that item."""
    if isinstance(value, str) and value.startswith("@"):
        return number_of(value[1:], prompt)
    if isinstance(value, list):
        return [resolve(v, prompt) for v in value]
    if isinstance(value, dict):
        return {k: resolve(v, prompt) for k, v in value.items()}
    return value


def builder_llm(
    replies: dict[str, Any], *, calls: list[str] | None = None, n: int = 60
) -> FakeLLMClient:
    """A fake answering each builder prompt from ``replies`` (agent -> reply dict, text or
    callable). ``calls`` collects the agents called, in order."""

    def answer(messages: Sequence[Message]) -> str:
        agent = agent_of(messages)
        if calls is not None:
            calls.append(agent or "?")
        reply = replies.get(agent or "")
        if reply is None:
            return json.dumps({"refusal": f"no scripted reply for {agent}"})
        if callable(reply):
            reply = reply(messages)
        if isinstance(reply, str):
            return reply
        return json.dumps(resolve(reply, messages[-1].content))

    script: list[Callable[[Sequence[Message]], str]] = [answer] * n
    return FakeLLMClient(list(script))


def _step(description: str, actor: str, tool: str, manual: bool = True) -> dict[str, Any]:
    return {"description": description, "actor": actor, "tool": tool, "manual": manual}


# --- School ------------------------------------------------------------------------------------

SCHOOL_REPLIES: dict[str, Any] = {
    "workflows": {
        "departments": [
            {"name": "Administration", "description": "Office, attendance and admissions"},
            {"name": "Accounts", "description": "Fees and receipts"},
        ],
        "workflows": [
            {
                "department": "Administration",
                "name": "Daily attendance",
                "description": "Class teachers record attendance and the office informs parents.",
                "pack_workflow": None,
                "steps": [
                    _step("Teacher marks attendance in the class register", "Teacher", "paper"),
                    _step("Office clerk copies registers into a spreadsheet", "Clerk", "Excel"),
                    _step("Clerk phones parents of absent students", "Clerk", "phone"),
                ],
                "evidence": [1],
            },
            {
                "department": "Accounts",
                "name": "Fee collection",
                "description": "Parents pay fees at the counter and receive a paper receipt.",
                "pack_workflow": None,
                "steps": [
                    _step("Accountant writes a receipt for each payment", "Accountant", "paper"),
                    _step("Accountant enters payments in the ledger", "Accountant", "Excel"),
                    _step("Accountant sends reminders for unpaid fees", "Accountant", "WhatsApp"),
                ],
                "evidence": [2],
            },
            {
                "department": "Administration",
                "name": "Admissions enquiries",
                "description": "Parents ask about admission by phone or at the office.",
                "pack_workflow": None,
                "steps": [
                    _step("Receptionist answers enquiry calls", "Receptionist", "phone"),
                    _step("Receptionist notes the enquiry in a register", "Receptionist", "paper"),
                ],
                "evidence": [],
            },
        ],
    },
    "inefficiencies": {
        "findings": [
            {
                "workflow": "@Daily attendance",
                "steps": ["s2", "s3"],
                "category": "duplicate_data_entry",
                "title": "Attendance copied twice",
                "description": "Paper registers are typed again into a spreadsheet each day.",
                "evidence": [1],
                "assumptions": [
                    {
                        "name": "Registers copied",
                        "low": 15,
                        "base": 20,
                        "high": 25,
                        "unit": "per day",
                        "basis": "assumption",
                    },
                    {
                        "name": "Minutes per register",
                        "low": 5,
                        "base": 8,
                        "high": 12,
                        "unit": "minutes",
                        "basis": "assumption",
                    },
                ],
            },
            {
                "workflow": "@Fee collection",
                "steps": ["s1", "s3"],
                "category": "manual_repetition",
                "title": "Fee reminders sent one by one",
                "description": "Each unpaid fee reminder is written and sent by hand.",
                "evidence": [2],
                "assumptions": [],
            },
        ]
    },
    "opportunities": {
        "opportunities": [
            {
                "title": "Digital attendance with parent alerts",
                "problem": "Attendance is written on paper and typed again.",
                "automation": "Teachers mark attendance on a phone; parents of absent students "
                "get a message automatically.",
                "business_value": "Less copying for the office and faster news for parents.",
                "inefficiencies": ["@Attendance copied twice"],
                "capabilities": [1],
                "modules": ["Attendance"],
                "effort": "low",
                "assumptions": [],
            },
            {
                "title": "Online fee receipts and reminders",
                "problem": "Receipts and reminders are written by hand.",
                "automation": "Receipts are generated on payment and reminders go out on a "
                "schedule after the accountant approves the list.",
                "business_value": "Fewer manual reminders and a clear record of payments.",
                "inefficiencies": ["@Fee reminders sent one by one"],
                "capabilities": [1],
                "modules": ["Fees"],
                "effort": "medium",
                "assumptions": [],
            },
            {
                "title": "Payroll for teachers",
                "problem": "Salaries are computed by hand.",
                "automation": "A payroll system.",
                "business_value": "Less work.",
                "inefficiencies": ["@Attendance copied twice"],
                "capabilities": [],
                "modules": ["Payroll"],
                "effort": "high",
                "assumptions": [],
            },
        ]
    },
    "blueprint": {
        "title": "Sunrise school office system",
        "summary": "Attendance and fees in one simple system for the office and teachers.",
        "modules": [
            {
                "name": "Attendance",
                "purpose": "Mark attendance and alert parents",
                "opportunities": ["@Digital attendance with parent alerts"],
            },
            {
                "name": "Fees",
                "purpose": "Receipts and reminders",
                "opportunities": ["@Online fee receipts and reminders"],
            },
        ],
        "key_screens": [
            {
                "name": "Class register",
                "module": "Attendance",
                "purpose": "Mark present or absent",
                "users": ["Teacher"],
            },
            {
                "name": "Fee desk",
                "module": "Fees",
                "purpose": "Record a payment",
                "users": ["Accountant"],
            },
        ],
        "data_entities": [
            {
                "name": "Student",
                "module": "Attendance",
                "fields": ["name", "class", "parent phone"],
            },
            {"name": "Payment", "module": "Fees", "fields": ["student", "amount", "date"]},
        ],
        "user_roles": [
            {"name": "Teacher", "description": "Marks attendance"},
            {"name": "Accountant", "description": "Records fees and approves reminders"},
        ],
        "integrations": [{"name": "WhatsApp", "purpose": "Parent messages", "required": False}],
        "automation_triggers": [
            {
                "name": "Absence alert",
                "module": "Attendance",
                "when": "A student is marked absent",
                "action": "Message the parent",
                "human_approval": False,
            },
            {
                "name": "Fee reminder",
                "module": "Fees",
                "when": "A fee is overdue",
                "action": "Prepare a reminder list",
                "human_approval": True,
            },
        ],
        "delivery_phases": [
            {"name": "Phase 1", "modules": ["Attendance"], "goal": "Attendance live"},
            {"name": "Phase 2", "modules": ["Fees"], "goal": "Fees live"},
        ],
        "risks": [
            {
                "risk": "Teachers may not adopt phones",
                "mitigation": "Short training and a paper fallback",
            }
        ],
        "out_of_scope": ["Payroll", "Exam results"],
    },
    "automation": {
        "automations": [
            {
                "opportunity": "@Digital attendance with parent alerts",
                "workflow": "@Daily attendance",
                "name": "Attendance alerts",
                "trigger": "A teacher submits the class register",
                "approver": "Office clerk",
                "proposed_steps": [
                    {
                        "description": "Teacher marks attendance on a phone",
                        "actor": "Teacher",
                        "automated": False,
                        "maps_to": ["s1"],
                        "new": False,
                        "human_checkpoint": False,
                    },
                    {
                        "description": "System compiles the daily attendance",
                        "actor": "System",
                        "automated": True,
                        "maps_to": ["s2"],
                        "new": False,
                        "human_checkpoint": False,
                    },
                    {
                        "description": "System messages parents of absent students",
                        "actor": "System",
                        "automated": True,
                        "maps_to": ["s3"],
                        "new": False,
                        "human_checkpoint": False,
                    },
                ],
            },
            {
                "opportunity": "@Online fee receipts and reminders",
                "workflow": "@Fee collection",
                "name": "Fee receipts and reminders",
                "trigger": "A payment is recorded or a fee becomes overdue",
                "approver": "Accountant",
                "proposed_steps": [
                    {
                        "description": "System generates the receipt",
                        "actor": "System",
                        "automated": True,
                        "maps_to": ["s1", "s2"],
                        "new": False,
                        "human_checkpoint": False,
                    },
                    {
                        "description": "Accountant approves the reminder list",
                        "actor": "Accountant",
                        "automated": False,
                        "maps_to": [],
                        "new": True,
                        "human_checkpoint": True,
                    },
                    {
                        "description": "System sends the approved reminders",
                        "actor": "System",
                        "automated": True,
                        "maps_to": ["s3"],
                        "new": False,
                        "human_checkpoint": False,
                    },
                ],
            },
        ]
    },
    "proposal": {
        "title": "Proposal: attendance and fees system for Sunrise Public School",
        "summary": "We suggest a simple system for attendance and fees, built in two phases.",
        "current_workflow_intro": "From public information, we understand your work as follows.",
        "proposed_workflow_intro": "With the system, routine copying and reminders are handled "
        "by the software, and staff approve what is sent.",
        "benefits": "Less time spent copying registers and writing reminders, and quicker "
        "information for parents.",
        "requirements": ["A list of classes and students", "One contact person in the office"],
        "next_steps": ["A short call to confirm the workflows", "A demo of the attendance screen"],
        "one_page": {
            "headline": "Attendance and fees, simplified",
            "summary": "A two-phase system that reduces copying and manual reminders.",
            "next_step": "A short call to confirm how your office works today.",
        },
    },
    "judge": {"findings": []},
}


# --- YouTube channel ---------------------------------------------------------------------------

CHANNEL_REPLIES: dict[str, Any] = {
    "workflows": {
        "departments": [
            {"name": "Content", "description": "Planning, recording and publishing videos"},
            {"name": "Community", "description": "Comments and sponsor messages"},
        ],
        "workflows": [
            {
                "department": "Content",
                "name": "Video publishing",
                "description": "Each video is edited, given a thumbnail and uploaded by hand.",
                "pack_workflow": None,
                "steps": [
                    _step("Editor exports the final cut", "Editor", "video editor"),
                    _step("Creator writes title, description and tags", "Creator", "YouTube"),
                    _step("Creator posts the link on social media", "Creator", "Instagram"),
                ],
                "evidence": [1],
            },
            {
                "department": "Courses",
                "name": "Cohort enrolment",
                "description": "Students apply through a form and are added to a group by hand.",
                "pack_workflow": None,
                "steps": [
                    _step("Student fills the application form", "Student", "Google Form"),
                    _step("Creator adds the student to the cohort group", "Creator", "WhatsApp"),
                ],
                "evidence": [5, 6],
            },
            {
                "department": "Community",
                "name": "Sponsor enquiries",
                "description": "Brands write by email and the creator replies one by one.",
                "pack_workflow": None,
                "steps": [
                    _step("Creator reads sponsor emails", "Creator", "email"),
                    _step("Creator replies with rates", "Creator", "email"),
                ],
                "evidence": [],
            },
        ],
    },
    "inefficiencies": {
        "findings": [
            {
                "workflow": "@Video publishing",
                "steps": ["s2", "s3"],
                "category": "manual_repetition",
                "title": "Descriptions and cross-posts written by hand",
                "description": "Each upload repeats the same description and posting steps.",
                "evidence": [1],
                "assumptions": [
                    {
                        "name": "Videos",
                        "low": 2,
                        "base": 3,
                        "high": 4,
                        "unit": "per week",
                        "basis": "assumption",
                    }
                ],
            },
            {
                "workflow": "@Sponsor enquiries",
                "steps": ["s1", "s2"],
                "category": "communication_gap",
                "title": "Sponsor emails answered one at a time",
                "description": "Rates are typed again for every brand.",
                "evidence": [],
                "assumptions": [],
            },
        ]
    },
    "opportunities": {
        "opportunities": [
            {
                "title": "Publishing checklist with description templates",
                "problem": "Every upload repeats the same writing.",
                "automation": "Templates fill descriptions and schedule cross-posts after the "
                "creator approves.",
                "business_value": "More time for making videos.",
                "inefficiencies": ["@Descriptions and cross-posts written by hand"],
                "capabilities": [1],
                "modules": ["Publishing"],
                "effort": "low",
                "assumptions": [],
            },
            {
                "title": "Sponsor enquiry inbox",
                "problem": "Sponsor emails are answered one at a time.",
                "automation": "Enquiries land in one list with a draft reply the creator edits.",
                "business_value": "Faster, consistent replies to brands.",
                "inefficiencies": ["@Sponsor emails answered one at a time"],
                "capabilities": [1],
                "modules": ["Sponsors"],
                "effort": "medium",
                "assumptions": [],
            },
        ]
    },
}

CHANNEL_REPLIES.update(
    {
        "blueprint": {
            "title": "Chalk and Code creator desk",
            "summary": "One place to prepare uploads and answer sponsors, approved by the creator.",
            "modules": [
                {
                    "name": "Publishing",
                    "purpose": "Templates and a checklist for each upload",
                    "opportunities": ["@Publishing checklist with description templates"],
                },
                {
                    "name": "Sponsors",
                    "purpose": "A shared inbox for brand enquiries",
                    "opportunities": ["@Sponsor enquiry inbox"],
                },
            ],
            "key_screens": [
                {
                    "name": "Upload checklist",
                    "module": "Publishing",
                    "purpose": "Prepare a video's text",
                    "users": ["Creator"],
                },
                {
                    "name": "Enquiry list",
                    "module": "Sponsors",
                    "purpose": "See and answer brands",
                    "users": ["Creator"],
                },
            ],
            "data_entities": [
                {
                    "name": "Video",
                    "module": "Publishing",
                    "fields": ["title", "description", "tags"],
                },
                {"name": "Enquiry", "module": "Sponsors", "fields": ["brand", "email", "status"]},
            ],
            "user_roles": [{"name": "Creator", "description": "Approves everything published"}],
            "integrations": [],
            "automation_triggers": [
                {
                    "name": "Draft description",
                    "module": "Publishing",
                    "when": "A video is ready",
                    "action": "Fill the description template",
                    "human_approval": True,
                },
                {
                    "name": "Draft reply",
                    "module": "Sponsors",
                    "when": "A brand writes",
                    "action": "Prepare a reply with the rate card",
                    "human_approval": True,
                },
            ],
            "delivery_phases": [
                {"name": "Phase 1", "modules": ["Publishing", "Sponsors"], "goal": "Both live"}
            ],
            "risks": [
                {"risk": "Templates feel repetitive", "mitigation": "The creator edits every draft"}
            ],
            "out_of_scope": ["Video editing", "Channel analytics"],
        },
        "automation": {
            "automations": [
                {
                    "opportunity": "@Publishing checklist with description templates",
                    "workflow": "@Video publishing",
                    "name": "Upload preparation",
                    "trigger": "The editor marks a video ready",
                    "approver": "Creator",
                    "proposed_steps": [
                        {
                            "description": "Editor exports the final cut",
                            "actor": "Editor",
                            "maps_to": ["s1"],
                        },
                        {
                            "description": "System fills title and description from a template",
                            "actor": "System",
                            "automated": True,
                            "maps_to": ["s2"],
                        },
                        {
                            "description": "Creator reviews the text",
                            "actor": "Creator",
                            "new": True,
                            "human_checkpoint": True,
                        },
                        {
                            "description": "System schedules the social posts",
                            "actor": "System",
                            "automated": True,
                            "maps_to": ["s3"],
                        },
                    ],
                },
                {
                    "opportunity": "@Sponsor enquiry inbox",
                    "workflow": "@Sponsor enquiries",
                    "name": "Sponsor replies",
                    "trigger": "A brand email arrives",
                    "approver": "Creator",
                    "proposed_steps": [
                        {
                            "description": "System lists the enquiry",
                            "actor": "System",
                            "automated": True,
                            "maps_to": ["s1"],
                        },
                        {
                            "description": "Creator edits and sends the drafted reply",
                            "actor": "Creator",
                            "maps_to": ["s2"],
                            "human_checkpoint": True,
                        },
                    ],
                },
            ]
        },
        "proposal": {
            "title": "Proposal: a creator desk for Chalk and Code",
            "summary": "We suggest a small tool that prepares uploads and sponsor replies for "
            "Chalk and Code, with the creator approving each one.",
            "current_workflow_intro": "From the channel's public pages, we understand the work "
            "as follows.",
            "proposed_workflow_intro": "Drafts are prepared by the tool; the creator reviews them.",
            "benefits": "Less repeated writing and quicker, consistent answers to brands.",
            "requirements": ["Your usual description template", "Your current rate card"],
            "next_steps": ["A short call to confirm the workflows"],
            "one_page": {
                "headline": "Less repeated writing for each upload",
                "summary": "Templates and a sponsor inbox, always approved by the creator.",
                "next_step": "A short call to confirm how you publish today.",
            },
        },
        "judge": {"findings": []},
    }
)

CLINIC_REPLIES: dict[str, Any] = {
    "workflows": {
        "departments": [{"name": "Front desk", "description": "Appointments and tokens"}],
        "workflows": [
            {
                "department": "Front desk",
                "name": "Phone appointments",
                "description": "Patients call to book and the receptionist writes it down.",
                "pack_workflow": None,
                "steps": [
                    _step("Receptionist answers the call", "Receptionist", "phone"),
                    _step("Receptionist writes the booking in a diary", "Receptionist", "paper"),
                    _step("Receptionist calls back to confirm", "Receptionist", "phone"),
                ],
                "evidence": [4],
            },
            {
                "department": "Front desk",
                "name": "Walk-in tokens",
                "description": "Walk-in patients get a paper token and wait to be called.",
                "pack_workflow": None,
                "steps": [
                    _step("Receptionist hands out a paper token", "Receptionist", "paper"),
                    _step("Receptionist calls out the next token", "Receptionist", ""),
                ],
                "evidence": [5],
            },
            {
                "department": "Clinical",
                "name": "Vaccination reminders",
                "description": "Parents are reminded of their child's next vaccination.",
                "pack_workflow": None,
                "steps": [
                    _step("Nurse checks the vaccination register", "Nurse", "paper"),
                    _step("Nurse phones parents with the due date", "Nurse", "phone"),
                ],
                "evidence": [2],
            },
        ],
    },
    "inefficiencies": {
        "findings": [
            {
                "workflow": "@Phone appointments",
                "steps": ["s1", "s3"],
                "category": "bottleneck",
                "title": "Bookings tie up the phone line",
                "description": "Every booking and confirmation is a call the receptionist takes.",
                "evidence": [4],
                "assumptions": [
                    {
                        "name": "Booking calls",
                        "low": 20,
                        "base": 35,
                        "high": 50,
                        "unit": "per day",
                        "basis": "assumption",
                    },
                    {
                        "name": "Minutes per call",
                        "low": 2,
                        "base": 4,
                        "high": 6,
                        "unit": "minutes",
                        "basis": "assumption",
                    },
                ],
            },
            {
                "workflow": "@Vaccination reminders",
                "steps": ["s1", "s2"],
                "category": "manual_repetition",
                "title": "Vaccination reminders made by phone",
                "description": "The nurse looks up due dates and calls each family.",
                "evidence": [2],
                "assumptions": [],
            },
        ]
    },
    "opportunities": {
        "opportunities": [
            {
                "title": "Online booking with SMS confirmation",
                "problem": "Bookings and confirmations all go through the phone.",
                "automation": "Patients pick a slot online and get a confirmation message; the "
                "receptionist sees the day's list.",
                "business_value": "Fewer calls at the front desk and fewer missed bookings.",
                "inefficiencies": ["@Bookings tie up the phone line"],
                "capabilities": [1],
                "modules": ["Appointments"],
                "effort": "medium",
                "assumptions": [],
            },
            {
                "title": "Vaccination due-date reminders",
                "problem": "Reminders depend on the nurse calling each family.",
                "automation": "Due dates are tracked and a reminder list is prepared for the "
                "nurse to approve and send.",
                "business_value": "Families hear in time without a call each.",
                "inefficiencies": ["@Vaccination reminders made by phone"],
                "capabilities": [1],
                "modules": ["Vaccinations"],
                "effort": "low",
                "assumptions": [],
            },
        ]
    },
    "blueprint": {
        "title": "Lotus clinic front desk",
        "summary": "Online booking and vaccination reminders for a small family clinic.",
        "modules": [
            {
                "name": "Appointments",
                "purpose": "Book and confirm slots",
                "opportunities": ["@Online booking with SMS confirmation"],
            },
            {
                "name": "Vaccinations",
                "purpose": "Track due dates and remind",
                "opportunities": ["@Vaccination due-date reminders"],
            },
        ],
        "key_screens": [
            {
                "name": "Day list",
                "module": "Appointments",
                "purpose": "Today's bookings",
                "users": ["Receptionist"],
            },
            {
                "name": "Due list",
                "module": "Vaccinations",
                "purpose": "Reminders to approve",
                "users": ["Nurse"],
            },
        ],
        "data_entities": [
            {"name": "Appointment", "module": "Appointments", "fields": ["patient", "slot"]},
            {
                "name": "Vaccination",
                "module": "Vaccinations",
                "fields": ["child", "vaccine", "due"],
            },
        ],
        "user_roles": [
            {"name": "Receptionist", "description": "Manages the day's bookings"},
            {"name": "Nurse", "description": "Approves vaccination reminders"},
        ],
        "integrations": [{"name": "SMS gateway", "purpose": "Confirmations", "required": True}],
        "automation_triggers": [
            {
                "name": "Booking confirmation",
                "module": "Appointments",
                "when": "A slot is booked",
                "action": "Send a confirmation",
                "human_approval": False,
            },
            {
                "name": "Reminder list",
                "module": "Vaccinations",
                "when": "A due date is near",
                "action": "Prepare the reminder list",
                "human_approval": True,
            },
        ],
        "delivery_phases": [
            {"name": "Phase 1", "modules": ["Appointments"], "goal": "Online booking live"},
            {"name": "Phase 2", "modules": ["Vaccinations"], "goal": "Reminders live"},
        ],
        "risks": [
            {
                "risk": "Older patients may keep calling",
                "mitigation": "Phone booking stays available",
            }
        ],
        "out_of_scope": ["Medical records", "Billing"],
    },
    "automation": {
        "automations": [
            {
                "opportunity": "@Online booking with SMS confirmation",
                "workflow": "@Phone appointments",
                "name": "Online booking",
                "trigger": "A patient books a slot",
                "approver": "Receptionist",
                "proposed_steps": [
                    {"description": "Patient books online", "actor": "Patient", "maps_to": ["s1"]},
                    {
                        "description": "System records the booking",
                        "actor": "System",
                        "automated": True,
                        "maps_to": ["s2"],
                    },
                    {
                        "description": "Receptionist checks the day list",
                        "actor": "Receptionist",
                        "new": True,
                        "human_checkpoint": True,
                    },
                    {
                        "description": "System sends the confirmation",
                        "actor": "System",
                        "automated": True,
                        "maps_to": ["s3"],
                    },
                ],
            },
            {
                "opportunity": "@Vaccination due-date reminders",
                "workflow": "@Vaccination reminders",
                "name": "Vaccination reminders",
                "trigger": "A vaccination falls due within a week",
                "approver": "Nurse",
                "proposed_steps": [
                    {
                        "description": "System lists due vaccinations",
                        "actor": "System",
                        "automated": True,
                        "maps_to": ["s1"],
                    },
                    {
                        "description": "Nurse approves the reminders",
                        "actor": "Nurse",
                        "new": True,
                        "human_checkpoint": True,
                    },
                    {
                        "description": "System sends the approved reminders",
                        "actor": "System",
                        "automated": True,
                        "maps_to": ["s2"],
                    },
                ],
            },
        ]
    },
    "proposal": {
        "title": "Proposal: online booking and reminders for Lotus Family Clinic",
        "summary": "We suggest online booking and vaccination reminders for Lotus Family Clinic.",
        "current_workflow_intro": "From the clinic's website, we understand the front desk "
        "works as follows.",
        "proposed_workflow_intro": "Bookings and reminder lists are prepared by the system; staff "
        "check them.",
        "benefits": "Fewer calls at the front desk and timely reminders for families.",
        "requirements": ["Your consultation hours", "The vaccination schedule you follow"],
        "next_steps": ["A short call to confirm the workflows"],
        "one_page": {
            "headline": "A calmer front desk",
            "summary": "Online booking and reminders, always checked by your staff.",
            "next_step": "A short call to confirm how bookings work today.",
        },
    },
    "judge": {"findings": []},
}

REPLIES_BY_ORG = {
    "Sunrise Public School": SCHOOL_REPLIES,
    "Lotus Family Clinic": CLINIC_REPLIES,
    "Chalk and Code": CHANNEL_REPLIES,
}


def org_router(messages: Sequence[Message]) -> str:
    """Replies for whichever sample organization and builder agent the prompt is about."""
    prompt = messages[-1].content
    match = re.search(r"^Organization: (.+?)(?: \(|,| in |$)", prompt, re.MULTILINE)
    name = match.group(1).strip() if match else ""
    replies = next((r for org, r in REPLIES_BY_ORG.items() if name.startswith(org)), None)
    agent = agent_of(messages)
    if agent == "judge":
        return json.dumps({"findings": []})
    reply = (replies or {}).get(agent or "")
    if reply is None:
        return json.dumps({"refusal": f"no scripted reply for {name} / {agent}"})
    return reply if isinstance(reply, str) else json.dumps(resolve(reply, prompt))
