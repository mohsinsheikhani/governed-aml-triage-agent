---
doc_id: POL-TM-002
version: 1
title: Monitoring Rules Handbook
effective_from: 2026-07-01
effective_to: null
access_label: standard
language: en
---
## 1 How to read a rule hit
A rule hit means that activity crossed a threshold set by the bank. It is a reason to look, not evidence of wrongdoing. Thresholds are the bank's own and are not legal limits.

## 2 Consolidation
Hits on the same customer within seven days are combined into one alert. After an alert is raised, new hits on that customer are suppressed for 120 days.

## 3 TM-001 Repeated cash below the declaration level
Fires on at least four cash deposits of AED 40,000 to 54,999.99 within ten days. Version 1 of the rule, used until 30 June 2026, required three deposits of AED 45,000 to 54,999.99 within seven days.

## 4 TM-002 Business pass-through
Fires when 30-day credits reach AED 400,000, debits are 95% to 105% of credits, and the closing balance is under 8% of credits.

## 5 TM-003 Many senders, fast exit
Fires when an individual receives AED 5,000 or more from at least five different people within ten days and at least 80% leaves within the same period or the three days that follow.

## 6 TM-004 New business, cash in several emirates
Fires when a business account opened less than 180 days ago receives at least AED 80,000 in cash across three or more emirates within 14 days.

## 7 TM-005 Credits far above expected activity
Fires when 30-day credits exceed three times the expected monthly credits and the excess is at least AED 100,000. Transfers between the customer's own accounts are excluded.
