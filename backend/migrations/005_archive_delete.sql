-- ============================================
-- Migration 005: archive and delete reports
-- ============================================
-- Run once in the Supabase SQL Editor.
--
-- Archived reports are hidden from the main history list but kept.
-- Until now there was no DELETE policy, so users could not remove their own
-- reports; this one allows it only for the owner.

ALTER TABLE research_tasks ADD COLUMN IF NOT EXISTS archived BOOLEAN NOT NULL DEFAULT false;

DROP POLICY IF EXISTS "Users can delete their own research" ON research_tasks;
CREATE POLICY "Users can delete their own research" ON research_tasks
    FOR DELETE USING (auth.uid() = user_id);
