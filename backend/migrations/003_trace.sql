-- ============================================
-- Migration 003: store each run's trace with its report
-- ============================================
-- Run once in the Supabase SQL Editor. Until it runs, reports are still saved
-- (without their trace).
--
-- trace = {"spans": [{"node", "start_s", "duration_s", "tokens"}, ...],
--          "token_usage": {...}, "citation_check": {...}, "safety": {...}}

ALTER TABLE research_tasks ADD COLUMN IF NOT EXISTS trace JSONB;
