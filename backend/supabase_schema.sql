-- ============================================
-- Supabase Schema for Multi-Agent Research Assistant
-- ============================================
-- 
-- HOW TO USE:
-- 1. Go to your Supabase dashboard (https://supabase.com)
-- 2. Open the SQL Editor (left sidebar → SQL Editor)
-- 3. Paste this entire file and click "Run"
--
-- WHY THIS TABLE STRUCTURE:
-- We store the ENTIRE research pipeline in one row:
-- - query: what the user asked
-- - sub_tasks: Planner Agent output (JSONB for flexibility)
-- - sources: Search Agent output (JSONB array of source objects)
-- - analysis: Analyzer Agent output (plain text)
-- - report: Writer Agent output (Markdown text)
-- - status: tracks pipeline progress (pending → in_progress → completed → failed)
--
-- WHY JSONB for sub_tasks and sources:
-- These fields contain structured data with variable shape.
-- JSONB lets us store complex nested objects without rigid schema,
-- and PostgreSQL can still query into them if needed.

CREATE TABLE IF NOT EXISTS research_tasks (
    id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    
    -- Link the task to the authenticated user
    user_id UUID REFERENCES auth.users(id) ON DELETE CASCADE,
    
    -- The user's original research question
    query TEXT NOT NULL,
    
    -- Pipeline status: pending, in_progress, completed, failed, cancelled
    status TEXT DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'completed', 'failed', 'cancelled')),
    
    -- Planner Agent output: list of sub-tasks (JSONB for flexibility)
    sub_tasks JSONB,
    
    -- Search Agent output: list of sources with URLs and content
    sources JSONB,
    
    -- Analyzer Agent output: structured analysis text
    analysis TEXT,
    
    -- Writer Agent output: final Markdown research report
    report TEXT,

    -- Per-step timing, tokens, citation and safety stats for the run
    trace JSONB,
    
    -- Timestamps for tracking
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- WHY this index:
-- The history sidebar queries by created_at DESC frequently.
-- An index makes this query fast even with many records.
CREATE INDEX IF NOT EXISTS idx_research_tasks_created_at 
    ON research_tasks (created_at DESC);

-- WHY this index:
-- The frontend filters by status (e.g., show only "completed" tasks).
CREATE INDEX IF NOT EXISTS idx_research_tasks_status 
    ON research_tasks (status);

-- Enable Row Level Security (Supabase best practice)
ALTER TABLE research_tasks ENABLE ROW LEVEL SECURITY;

-- Secure policies for authenticated users
CREATE POLICY "Users can view their own research" ON research_tasks
    FOR SELECT USING (auth.uid() = user_id);

CREATE POLICY "Users can insert their own research" ON research_tasks
    FOR INSERT WITH CHECK (auth.uid() = user_id);

CREATE POLICY "Users can update their own research" ON research_tasks
    FOR UPDATE USING (auth.uid() = user_id);


-- ============================================
-- Uploaded documents (same as migrations/002_documents.sql)
-- ============================================
CREATE TABLE IF NOT EXISTS documents (
    id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    pages INT NOT NULL DEFAULT 0,
    chunks INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS document_chunks (
    id BIGSERIAL PRIMARY KEY,
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    chunk_index INT NOT NULL,
    page INT NOT NULL,
    content TEXT NOT NULL,
    embedding JSONB          -- 384 floats (bge-small), or NULL if embeddings are off
);

CREATE INDEX IF NOT EXISTS idx_documents_user ON documents (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_document_chunks_document ON document_chunks (document_id);

ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_chunks ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Users can view their own documents" ON documents
    FOR SELECT USING (auth.uid() = user_id);
CREATE POLICY "Users can add their own documents" ON documents
    FOR INSERT WITH CHECK (auth.uid() = user_id);
CREATE POLICY "Users can update their own documents" ON documents
    FOR UPDATE USING (auth.uid() = user_id);
CREATE POLICY "Users can delete their own documents" ON documents
    FOR DELETE USING (auth.uid() = user_id);

CREATE POLICY "Users can view their own chunks" ON document_chunks
    FOR SELECT USING (auth.uid() = user_id);
CREATE POLICY "Users can add their own chunks" ON document_chunks
    FOR INSERT WITH CHECK (auth.uid() = user_id);
CREATE POLICY "Users can delete their own chunks" ON document_chunks
    FOR DELETE USING (auth.uid() = user_id);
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

-- Migration 005: archive and delete
ALTER TABLE research_tasks ADD COLUMN IF NOT EXISTS archived BOOLEAN NOT NULL DEFAULT false;

DROP POLICY IF EXISTS "Users can delete their own research" ON research_tasks;
CREATE POLICY "Users can delete their own research" ON research_tasks
    FOR DELETE USING (auth.uid() = user_id);
