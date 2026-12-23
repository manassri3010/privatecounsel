-- Helpful not-found (#119, decision 030): the closest pages shown with a not-found or partial answer, kept with
-- the answer so the conversation shows them again. [ClosestPage]: never citations.
ALTER TABLE messages ADD COLUMN closest jsonb NOT NULL DEFAULT '[]';
