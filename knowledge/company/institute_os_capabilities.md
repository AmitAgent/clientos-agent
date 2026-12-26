---
title: Institute OS capabilities
doc_type: capabilities
---

# Institute OS capabilities

## Overview

Institute OS is an integrated digital management system for schools and coaching institutes. It has been tested with demo data and is now preparing for its first real-institute pilot. It is an already-built multi-tenant SaaS product. It manages admissions, students and guardians, fees, attendance, exams, parent views, staff and notifications in one system. Release status: tested end to end with demo data. It has not been deployed or released for live operations at a real institute, so never say an institute already uses it. It is a finished product looking for its first pilot institute, not a new software development project. Availability and fit are confirmed with the owner.

## Status levels used in this document

Built and tested in development means the code is merged with automated tests and was tested with demo data, but no real institute uses it yet. Built with mock services only means the feature works against test stand-ins, not real accounts. Planned means it is on the roadmap and not built. In live use at institutes: none at this time.

## Public website and admission enquiry (built and tested in development)

A configurable public institute website with a contact form, and a public admission enquiry form with a staff list. Phone numbers need at least 10 digits. Everything public is closed by default and must be switched on.

## Students, guardians and admissions (built and tested in development)

Student and guardian records with verified links between them. Admission applications with duplicate review, admission numbers and enrollment.

## Academic structure for schools and coaching (built and tested in development)

School structure: academic years, classes, sections and subjects, with student placement. Coaching structure: courses and batches with timings, seats, subject links and batch assignments. Seed data and screens exist for both.

## Staff and teachers (built and tested in development)

Staff records with a home branch and account link. Teacher assignments to classes and batches, and a check for who can teach a group.

## Fees, invoices, payments and receipts (built and tested in development)

Fee heads and fee structures, fee accounts, invoice generation with balances, invoice cancellation and revisions. Payment recording with allocation and reversals. Receipts (including PDF) and finance reports. Amounts in the demo data are sample values.

## Attendance (built and tested in development)

Attendance sessions, marking, corrections and an owner view.

## Exams and marks (built and tested in development)

Grade scales, exams, marks entry, approval by a separate approver, and corrections.

## Homework, resources, timetable and syllabus (built and tested in development)

Homework and resource uploads with private storage, with parent view and downloads. Timetable with clash checks, syllabus units and lesson progress.

## Parent portal and notices (built and tested in development)

Guardian sign-in and read-only parent views of their own child: receipts, attendance and notices. Parents can set notification preferences.

## Owner dashboard, tasks and approvals (built and tested in development)

An owner dashboard with students, attendance and fee reports and waiting work. Tasks, temporary access grants, and an approval engine that includes fee changes.

## Notifications and WhatsApp receipts (built with mock services only)

WhatsApp receipt delivery with retries, consent checks, delivery status and resend. A notification system with settings, opt-outs, email channel and history. These run against mock providers only. No WhatsApp Business account and no email provider is connected, so real WhatsApp or email delivery is not available yet.

## AI content workspace and YouTube connection (built with mock services only)

An AI workspace for content with an AI budget guard, and a YouTube channel connection using Google sign-in with encrypted tokens. These run against mock services only. No AI provider key and no Google Cloud project are connected, so real AI or YouTube features are not available yet.

## Integrations

Not verified with real accounts: WhatsApp Business, email delivery, Google and YouTube, and AI text providers. Payment gateways, SMS and accounting systems are not confirmed as built. Do not claim any integration is available.

## Limits

- Not yet deployed or released for live operations at a real institute.
- A manual check on a real phone has not been done, and the final quality gate has not been run.
- Real WhatsApp, email, AI and YouTube accounts are not connected.
- Certificate automation, and video, thumbnail, live-broadcast and weekly autopilot AI features are planned only.
- The platform runs as a web application. Do not promise automation percentages or savings.
