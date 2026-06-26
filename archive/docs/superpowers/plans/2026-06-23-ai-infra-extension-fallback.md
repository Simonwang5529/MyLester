# AI Infra Extension Fallback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a full-pool panel-based extension fallback so AI Infra opportunity routing can classify extended names outside the top-N selector, while keeping selector-derived features authoritative when present.

**Architecture:** Compute deterministic extension features from the pool daily price panel in the artifact builder, pass them into the snapshot classifier keyed by ticker, and merge them as fallback-only inputs ahead of existing leader-filter components. Keep routing logic unchanged and expose input-source coverage so the report distinguishes selector evidence from panel fallback coverage.

**Tech Stack:** Python, pytest, JSON artifact builders, existing shadow-live opportunity snapshot pipeline

---
