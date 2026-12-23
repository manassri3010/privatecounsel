-- Follow-ups (#118, decision 028): the standalone question a follow-up was rewritten into, which is what was
-- searched and answered. NULL when the message was searched as written, or wasn't searched.
ALTER TABLE messages ADD COLUMN searched_for text;
