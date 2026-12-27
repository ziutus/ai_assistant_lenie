-- Skrypt tworzenia tabel dla projektu Stalker Web Documents
-- Baza danych: lenie-ai (PostgreSQL)

-- Przełączenie na nową bazę danych i instalacja rozszerzeń
\c "lenie-ai";


-- Tworzenie tabeli dla embeddings
CREATE TABLE IF NOT EXISTS public.document_embeddings (
                                                          id SERIAL PRIMARY KEY,
                                                          document_id INTEGER NOT NULL,
                                                          language VARCHAR(10),
                                                          text TEXT,
                                                          text_original TEXT,
                                                          embedding halfvec, -- fp16; bez ustalonego wymiaru — obsługa wielu modeli o różnych wymiarach
                                                          model VARCHAR(100) NOT NULL,
                                                          created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                                                          index_version SMALLINT NOT NULL DEFAULT 1, -- patrz library/embedding_chunking.py
                                                          FOREIGN KEY (document_id) REFERENCES public.documents(id) ON DELETE CASCADE
);


CREATE INDEX IF NOT EXISTS idx_document_embeddings_document_id ON public.document_embeddings(document_id);
CREATE INDEX IF NOT EXISTS idx_document_embeddings_model ON public.document_embeddings(model);

-- Brak indeksów wektorowych: wyszukiwanie to dokładny seq scan po wierszach danego modelu.
-- Progi i warunki dodania HNSW: docs/adr/adr-020-search-indexing-deferred.md

-- Potwierdzenie utworzenia tabel
SELECT 'Table document_embeddings created successfully in lenie-ai database' as status;