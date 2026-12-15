-- Unapplied definition for the existing private store owner. Never run at startup.
-- The reader needs only SELECT on this view. No direct archive ACL changes.
-- Compare tags over the exact ASCII digests without disclosing the stored values.
CREATE VIEW public.nico_review_owner_status_v2 WITH (security_barrier=true) AS
SELECT slot AS kind, sha256(convert_to(binding, 'UTF8')) AS tag, withdrawn
FROM ONLY public.nico_review_roles
WHERE slot IN ('owner', 'reviewer')
UNION ALL
SELECT 'candidate', sha256(convert_to(k.candidate_sha256, 'UTF8')),
       e.grant_id IS NULL OR e.grant_id !~ '^[a-f0-9]{64}$' OR e.grant_id = repeat('0', 64)
       OR k.response_sha256 !~ '^[a-f0-9]{64}$'
       -- Match _fingerprint's compact ASCII array and unpadded base64url inside
       -- the store. A substituted enrollment must not hide a withdrawn grant.
       OR k.candidate_sha256 IS DISTINCT FROM encode(sha256(convert_to(
           replace(json_build_array('nico.natural-source.webauthn-es256.v1', 'github:235159333',
               e.grant_id, translate(encode(k.credential_id,'base64'), E'+/=\n\r', '-_'),
               translate(encode(k.public_key,'base64'), E'+/=\n\r', '-_'),
               k.counter, k.response_sha256)::text, ' ', ''), 'UTF8')), 'hex')
       OR EXISTS (SELECT FROM ONLY public.nico_review_natural_withdrawals w
                  WHERE w.subject_sha256 IN (k.candidate_sha256, e.grant_id))
FROM ONLY public.nico_review_natural_candidate k
LEFT JOIN ONLY public.nico_review_natural_enrollment e USING (root)
WHERE k.root = 'f953264521de6ed563313af210ee36b90ac238bfc5dadd553655525a21a03679'
UNION ALL
SELECT 'withdrawal', sha256(convert_to(subject_sha256, 'UTF8')), true
FROM ONLY public.nico_review_natural_withdrawals;
