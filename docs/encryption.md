# Field-level encryption of personal data

Built 5 December 2026 (issue #35). Platform encryption protects data on disk; field-level encryption also protects personal details from anyone who can read the triple store or a backup but does not hold the key.

## What is encrypted

The fields named in `encrypted_fields` (chart: `api.fieldEncryption.fields`), as `type.field`, comma-separated. The default is **people's email and employee ID** (`people.email,people.employeeId`): the need-to-know fields. Add `people.name` to encrypt names too, or any other text field of any type. References (such as *Reports to*), IDs, numbers and dates cannot be encrypted, because the graph is built on them; the service refuses to start with such a field named.

They are sealed wherever VeroMesh stores them: each source's graph, the claims that record what each source said, the effective model, changesets waiting to be committed, and therefore every backup. The decision log encrypts personal fields in new entries with the same key, because those entries take their values from the model; entries written before encryption was switched on are left as they are, since the log's hash chain must not change.

## How it works

- **Sealed values.** A value is stored as `vmenc:1:<type.field>:<index>:<ciphertext>`. The ciphertext is AES-256-SIV with the field as associated data, so a value copied into another field does not open. SIV is deterministic: the same value always seals the same way, so VeroMesh compares, resolves and reports conflicts between sources on sealed values exactly as on plain ones.
- **Blind index.** The index is a keyed hash (HMAC-SHA256) of the value ignoring case, under a separate key. Exact lookups use it: a person signing in, or the Teams bot, is matched to their People row by email without opening anyone's address. There is no partial or fuzzy search on encrypted fields.
- **Reading.** Values are opened only on the way out: API and MCP answers (JSON), and the model's exports (RDF, GraphML, CSV), are opened just before they are sent, so everyone sees exactly what they saw before. Need to know still decides who sees these fields at all. Notices open the address they are sent to. The triple store queried directly (Fuseki) and backups stay sealed.

## Keys

Envelope encryption: one data key per install (96 random bytes), made when encryption is first switched on, **wrapped** by a key-encryption key and kept, wrapped, in the store (graph `urn:veromesh:field-keys`). Backups therefore carry the wrapped key, and a restore needs only the wrapping key. The wrapper is chosen with `field_encryption` (chart `api.fieldEncryption.provider`):

| Provider | Wrapping key | Settings |
|---|---|---|
| `local` | AES-256-GCM key in a Kubernetes Secret. With no `existingSecret` the chart makes one and keeps it across upgrades and uninstalls. | `VEROMESH_FIELD_KEK` (base64 of 32 bytes); `VEROMESH_FIELD_KEK_PREVIOUS` during a rotation |
| `openbao` | An OpenBao (or Vault) Transit key; the key never leaves OpenBao. | `field_openbao_url`, `field_openbao_key` (default `veromesh-fields`), `field_openbao_mount` (`transit`), a token in `VEROMESH_FIELD_OPENBAO_TOKEN` or a file (`field_openbao_token_file`) |
| `azure-keyvault` | An RSA key in Azure Key Vault (`wrapkey`/`unwrapkey`, RSA-OAEP-256), signed in with the pod's workload identity. | `field_keyvault_key` (the key's URL); the identity needs *wrap key* and *unwrap key* on it |

**Keep the wrapping key safe and backed up.** Without it, neither the running install nor any backup can open the encrypted fields. A start with the wrong key stops rather than making a new data key.

**Rotation** never re-encrypts data: the same data key is wrapped again under the wrapping key's current version (`POST /api/v1/admin/field-encryption/rewrap`, administrators; on the decision log).

- OpenBao: rotate the Transit key, then rewrap (Transit's own `rewrap`; the data key never leaves OpenBao).
- Key Vault: make a new key version, then rewrap.
- Local: set the new key as `VEROMESH_FIELD_KEK` and the old one as `VEROMESH_FIELD_KEK_PREVIOUS`, restart, rewrap, then remove the old key.

`GET /api/v1/admin/field-encryption` shows whether encryption is on, which fields are encrypted and what wraps the key (never the key itself).

## Switching it on for an existing install

1. Set the provider (and the fields) and upgrade. The data key is made and wrapped at the first start.
2. Call `POST /api/v1/admin/field-encryption/seal-existing` once. It seals every value stored in the clear before encryption was on, in the source graphs, the claims and waiting changesets, then rebuilds the effective model from them. It clears the recent-change feed that other replicas follow (a replica with no record reads the model again). Call it again after adding a field.
3. Take a new backup. Earlier backups still hold the fields in the clear; delete them once they are no longer needed.

## Effects

- **Search and matching.** Exact matches only, through the blind index. Matching people across sources by an encrypted field still works, because equal values seal the same way. Names are not encrypted by default, so search on the Model map is unchanged.
- **DataHub.** Unchanged: only roles are published, never people.
- **Performance.** Sealing is done once per value when it is written. Opening is done per answer, and only for answers that contain a sealed value.
- **Backups and restore.** The backup holds the wrapped data key with the data. Restore as before (`scripts/veromesh-backup.sh restore`); the restored install needs the same wrapping key.
