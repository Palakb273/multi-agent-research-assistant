-- ============================================
-- Migration 002: uploaded documents for research (RAG)
-- ============================================
-- Run once in the Supabase SQL Editor on an existing project.
-- (New projects get this from supabase_schema.sql.)
--
-- documents        one row per uploaded PDF
-- document_chunks  the PDF split into passages, with an optional embedding
--
-- WHY embeddings in JSONB and not pgvector: a user's documents are small
-- (a few hundred chunks), so similarity is computed in the backend after
-- loading that user's chunks. JSONB needs no database extension; pgvector
-- becomes worth it when one search has to scan many thousands of chunks.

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
