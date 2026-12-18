-- ============================================
-- Migration 004: public share links for reports
-- ============================================
-- Run once in the Supabase SQL Editor.
--
-- A report is shared by giving it a random share_id. Anyone with the link can
-- read THAT report through get_shared_report(), but there is no policy that
-- lets anonymous users select from research_tasks, so shared reports can't be
-- listed or enumerated. The function returns only the public fields.

ALTER TABLE research_tasks ADD COLUMN IF NOT EXISTS share_id UUID UNIQUE;

CREATE OR REPLACE FUNCTION get_shared_report(p_share_id UUID)
RETURNS TABLE (query TEXT, report TEXT, analysis TEXT, created_at TIMESTAMPTZ)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT query, report, analysis, created_at
    FROM research_tasks
    WHERE share_id = p_share_id AND status = 'completed'
$$;

REVOKE ALL ON FUNCTION get_shared_report(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION get_shared_report(UUID) TO anon, authenticated;
