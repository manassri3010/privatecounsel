-- The intent router (#117, decision 027): what kind of message each question was. Follow-ups (#118) read it to
-- find the last real question; the evals read it to score the router. NULL for messages from before the router.
ALTER TABLE messages ADD COLUMN intent text
    CHECK (intent IN ('question', 'follow_up', 'about_matter', 'greeting', 'out_of_scope'));
