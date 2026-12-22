-- Private proposal only. Apply separately before enabling requester admission.
-- Never expire or truncate. Retire only after independent fleet reconciliation.
CREATE TABLE nico_requester_activity (
    attempt uuid PRIMARY KEY
);
