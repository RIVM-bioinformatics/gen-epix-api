Creation Date: December 1, 2026

# Batch Upload

This chapter describes how the apps take in data in bulk: an upload command carries a
batch of records with their related records, and the app checks the whole batch and then
stores it as one unit of work. The mechanism is shared: commondb defines the payload
models, the command options and a `BatchUploader` that does the work; each app adds its own
payload classes and an uploader subclass with app-specific checks. (Source:
`gen_epix/commondb/domain/model/upload.py#L219-L1238`; Source:
`gen_epix/commondb/domain/command/base.py#L67-L125`; Source:
`gen_epix/commondb/services/upload.py#L30-L2647`)

---

## 1. Where It Is Used

| App | Command | Endpoint | Parent | Children | Uploader |
|---|---|---|---|---|---|
| SEQDB | `UploadSamplesCommand` | `POST /v1/upload/samples` | `Sample` | read sets, sequences, taxonomies, classifications, profiles, PCR and AST measurements | `SampleBatchUploader` |
| CASEDB | `UploadCasesCommand` | `POST /v1/upload/cases` | `Case` | read sets, sequences (stored in SEQDB) | `CaseBatchUploader` |
| OMOPDB | `UploadPersonsCommand` | `POST /v1/upload/persons` | `Person` | specimens, observations, measurements, measurement relations | `PersonBatchUploader` |

The endpoints are thin: they build the command and call `app.handle`, like every other
route. (Source: `gen_epix/seqdb/api/seq.py#L346`; Source: `gen_epix/casedb/api/case.py#L188`;
Source: `gen_epix/omopdb/api/omop.py#L36`; Source:
`gen_epix/seqdb/services/seq/upload.py#L20-L97`; Source:
`gen_epix/casedb/services/case/upload.py#L37-L64`; Source:
`gen_epix/omopdb/services/omop/upload.py#L21-L40`)

---

## 2. The Payload

A batch is a list of **parents for upload**. Each one holds an optional parent record, the
child records that belong to it, and optional external identifiers:

```text
BaseBatchForUpload            e.g. SampleBatchForUpload
├── id, created_at
└── <parents field>: list[ParentForUpload]            e.g. samples: list[SampleForUpload]
    ├── id                    the parent's id, if known
    ├── <parent field>        the parent record itself, if it is created or updated
    ├── identifiers           external ids (issuer + external id)
    └── <children fields>     one list per child type, e.g. seqs: list[SeqForUpload]
        └── child             a "ForUpload" version of the child model
```

(Source: `gen_epix/commondb/domain/model/upload.py#L219-L300`; Source:
`gen_epix/commondb/domain/model/upload.py#L750-L780`)

- **Class variables describe the structure.** A `ParentForUpload` subclass names its parent
  class and field, the field per child type, the child's `ForUpload` class, the child's
  field that points back to the parent, and links between children of the same parent
  (such as a sequence pointing at its read set). The uploader reads these to process any
  app's batch the same way. (Source: `gen_epix/commondb/domain/model/upload.py#L244-L280`)
- **Children are processed in dependency order.** `CHILD_ORDER` is derived from the links
  between child models, so a child is always created after the sibling it points to.
  (Source: `gen_epix/commondb/domain/model/upload.py#L279-L330`)
- **`ForUpload` children may link by id or by code.** A child can name its reference data
  (such as its protocol) by `*_id` or by `*_code`; verification fills in the id from the
  code. The null id (`NULL_ID`) means "not given". (Source:
  `gen_epix/seqdb/domain/model/seq/upload.py#L55-L75`)
- **Records can be found by external identifier.** A parent or child that has no id but
  has identifiers is matched to a stored record by those identifiers. Identifier issuers
  can be given by id or code. (Source: `gen_epix/commondb/domain/model/upload.py#L42-L118`)
- **The batch validates itself.** Parent ids, child ids and identifiers must be unique
  within the batch, and links between children may not cross parents. (Source:
  `gen_epix/commondb/domain/model/upload.py#L793-L1000`)
- **Batches can be split and combined.** `subset` keeps some parents with all their
  children; `merge` concatenates several batches into a new one. Subclasses keep any
  batch-level data in step. (Source: `gen_epix/commondb/domain/model/upload.py#L1040-L1145`)

---

## 3. Command Options

Every upload command mixes in `UploadBatchCommandMixin`:

| Option | Default | Meaning |
|---|---|---|
| `verify_only` | `False` | Check the batch and report, but store nothing |
| `on_exists` | `ERROR` | What to do with a record that already exists: `ERROR`, `UPDATE` or `SKIP` |
| `on_new` | `CREATE` | What to do with a record that does not exist: `ERROR`, `CREATE` or `SKIP` |
| `fail_batch_on_item_error` | `True` | If `False`, items that fail verification are left out and the rest is still uploaded |

A new record skipped by `on_new=SKIP` is never stored, so its children and identifiers are
skipped too. An existing record skipped by `on_exists=SKIP` keeps its children: they can
still be added. (Source: `gen_epix/commondb/domain/command/base.py#L67-L113`; Source:
`gen_epix/commondb/services/upload.py#L299-L324`)

---

## 4. Lifecycle

`BatchUploader.upload_batch` runs the whole upload:

```text
upload_batch(cmd)
  -> verify_user_rights          RBAC: the user has a role allowed to upload
  -> init_batch_upload_result    one PENDING result per parent, child and identifier
  -> with uow:
       -> verify_batch           reads only; resolves ids; records errors per item
       -> propagate failures     a failed child or identifier fails its parent
       -> failed?                decide: stop, or go on without the failed parents
       -> verify_only?           mark what is left SKIPPED and return; nothing stored
       -> stop?                  return; nothing stored
       -> upsert_batch           writes; any failure rolls back the unit of work
  -> resolve_status              batch status from the item statuses
```

(Source: `gen_epix/commondb/services/upload.py#L134-L240`)

**Authorization.** The upload command is authorized in the `BEFORE` phase like any command
(permission `E` for `ORG_USER` in all three apps), and `verify_user_rights` checks that the
user has a role of at least `ORG_USER`. Access that depends on the data, such as CASEDB's
access to data collections, can only be checked once verification knows which records
exist, so it is part of verification. The upload writes through the repository, not
through the CRUD commands of the models it stores; see
[Security §4](./03-Security.md#reference-data-registered-by-an-upload) for what that means
for reference data. (Source: `gen_epix/commondb/services/upload.py#L326-L353`; Source:
`gen_epix/casedb/services/case/upload.py#L532-L613`)

**Verification never writes.** `verify_only` and a failed verification both return from
inside the unit of work without a rollback, so verification must not store anything.

**Verification does not fail fast.** It keeps checking after an error, so that the caller
gets every problem in one result.

**Errors on items and on the batch.** An error recorded on a parent, child or identifier
result fails that item. An error recorded on the batch result fails the batch. After a
failed verification, the other parents are still uploaded only if
`fail_batch_on_item_error=False`, every failure can be traced to a parent, and some parent
has work left. A batch error always stops the whole batch. (Source:
`gen_epix/commondb/services/upload.py#L242-L297`)

---

## 5. Verification

The base `verify_batch` runs these steps in order. Each step updates the results in place;
a step that fails an item still lets later steps check the rest. (Source:
`gen_epix/commondb/services/upload.py#L442-L467`)

| Step | What it does |
|---|---|
| `verify_parents_identifiers` | Resolves identifier issuers (by id or code), checks the parent identifiers, and fills in the parent id of a parent found by identifier |
| `verify_children_identifiers` | The same for children |
| `verify_children` | Checks that given child ids exist and belong to the right parent; derives a missing parent id from a child; marks each child new or existing and applies `on_new`/`on_exists` |
| `verify_parents` | Checks that given parent ids exist; marks each parent new or existing and applies `on_new`/`on_exists` |
| `verify_refdata` | Hook for reference-data checks; does nothing in the base class |
| `verify_immutable_fields` | For records that will be updated, reads the stored records once and fails an item that would change a field that may not change after creation |

(Source: `gen_epix/commondb/services/upload.py#L490-L1165`; Source:
`gen_epix/commondb/services/upload.py#L2289-L2415`)

Which stored fields may change is declared per app in `STORED_MODEL_FIELD_PROPS`: a field
is immutable unless marked mutable always, or mutable while still empty. (Source:
`gen_epix/fastapp/model.py#L619-L640`; Source: `gen_epix/seqdb/domain/model/__init__.py#L190-L208`)

`verify_link_id` is the shared helper for links by id or code. It reads the linked records
in one query, checks that a given id exists and matches a given code, and fills in the id
when only a code is given. Links to another service go through that service's CRUD
command instead of the repository. (Source: `gen_epix/commondb/services/upload.py#L1792-L1963`)

The apps extend verification around the base steps:

| App | Extra verification |
|---|---|
| SEQDB | Batch protocols and categories first (§8); per child type: protocol and its type, sequence hashes, links to sequences and read sets; profile reference data (loci, alleles, reference sequences); `verify_immutable_fields` last |
| CASEDB | Sends the read sets and sequences to SEQDB's upload with `verify_only=True` first; after the base steps: default data collection, data-collection access (ABAC), and case content |
| OMOPDB | After the base steps: person content |

(Source: `gen_epix/seqdb/services/seq/upload.py#L37-L59`; Source:
`gen_epix/casedb/services/case/upload.py#L94-L141`; Source:
`gen_epix/omopdb/services/omop/upload.py#L56-L91`)

---

## 6. Upsert

The base `upsert_batch` writes in an order that guarantees every link points at a stored
record:

1. `create_refdata`: hook for reference data the batch brings; does nothing in the base
   class.
2. `create_parents`, then `update_parents`.
3. `create_children`, then `update_children`, per child type in `CHILD_ORDER`.
4. `create_parent_identifiers`, then `create_child_identifiers`: last, because they link
   to parents and children that must exist first.

Updates reuse the stored records that verification already read. If any step fails, the
unit of work is rolled back and the batch reports the errors instead of raising. (Source:
`gen_epix/commondb/services/upload.py#L469-L488`; Source:
`gen_epix/commondb/services/upload.py#L1167-L1475`; Source:
`gen_epix/commondb/services/upload.py#L1606-L1790`; Source:
`gen_epix/commondb/services/upload.py#L2416-L2500`)

SEQDB creates batch reference data first and calculates sequence distances for new
profiles after the children. CASEDB stores the cases and then sends the read sets and
sequences to SEQDB; that second call is a separate transaction, so a case upload and its
sample upload are not atomic together. (Source:
`gen_epix/seqdb/services/seq/upload.py#L61-L84`; Source:
`gen_epix/casedb/services/case/upload.py#L37-L46`)

---

## 7. Results

The result mirrors the payload: a batch result holds one `ParentUploadResult` per parent,
which holds a result per child and per identifier, in the same order as the payload.
(Source: `gen_epix/commondb/domain/model/upload.py#L134-L216`; Source:
`gen_epix/commondb/domain/model/upload.py#L605-L750`; Source:
`gen_epix/commondb/domain/model/upload.py#L1147-L1238`)

- **Status.** Each result starts `PENDING` and ends `CREATED`, `UPDATED`, `SKIPPED` or
  `FAILED`. A failed result always has an error log; a successful one never has. `id` holds
  the id of the stored record and `is_new` whether it was created.
- **Logs.** Each result has log items with a severity and a fixed code, such as `f5e09001`
  for a changed immutable field. Callers and tests check codes, not message text.
- **Propagation.** A failed child or identifier fails its parent (`6a1f3d0c`), so a client
  that only checks parent statuses sees every failure.
- **Batch status.** `resolve_status` sets the batch to `SKIPPED`, `CREATED` or `UPDATED` if
  every item has that status, `FAILED` if any item failed, and `PROCESSED` otherwise.
- **Data issues.** A parent result can carry data issues: problems found in the content,
  with the original and any corrected value. CASEDB and OMOPDB report content validation
  this way.

---

## 8. Reference Data Carried in the Batch

Children normally link to reference data that is already stored and maintained through its
own CRUD commands. A batch can also carry new reference data itself, so that a single
upload is enough when a record needs something new. SEQDB's `SampleBatchForUpload` carries
three kinds:

| Field | Contents | Created with |
|---|---|---|
| `alleles` | New alleles referenced by the batch's allele profiles; the id is the sequence hash | `CREATE_SOME`, or `UPSERT_SOME` unless `on_exists=ERROR` |
| `protocols` | New protocols with caller-supplied codes (`ProtocolForUpload`); rules in [SEQDB Protocols](./02c-Protocols.md) §5 | `CREATE_SOME` only: an upload never updates a stored protocol |
| `seq_categories` | Sequence categories that classifications reference by code (`SeqCategoryForUpload`); rules below | `CREATE_SOME` only, with warning `391d12ff` per created category |

All are created at the start of the upsert, before the samples. `merge` combines them
across batches and `subset` drops the ones no remaining child references. (Source:
`gen_epix/seqdb/domain/model/seq/upload.py#L837-L880`; Source:
`gen_epix/seqdb/domain/model/seq/upload.py#L925-L1090`; Source:
`gen_epix/seqdb/services/seq/upload_upsert_batch.py#L15-L116`)

### Pending Link Objects

A child that links to a batch protocol or category points at something that is not stored
yet.
Verification must accept that link without storing anything (§4). The uploader therefore
keeps **pending link objects**, `BatchUploader.pending_link_objs`: per model class, the
objects that the batch provides and verification has accepted. They exist only in memory
and are reset at the start of every upload. (Source:
`gen_epix/commondb/services/upload.py#L48-L55`; Source:
`gen_epix/commondb/services/upload.py#L157-L161`)

| Lookup | Where | What it does with pending objects |
|---|---|---|
| Link by id or code (`verify_link_id`) | commondb, any model | `_get_link_id_code_maps` reads the stored id/code pairs, then adds each pending object whose id or code was asked for |
| Full protocol records | SEQDB | `_read_protocols` reads stored ids with `READ_SOME` and takes pending ones from memory; a pending id is never passed to `READ_SOME`, which raises on a missing id |

(Source: `gen_epix/commondb/services/upload.py#L1872-L1963`; Source:
`gen_epix/seqdb/services/seq/upload_verify_batch_protocols.py#L138-L177`)

### Batch Categories

A client that classifies by what a tool predicts, such as a serotype, can't know which
categories are stored. It sends the category of each classification in
`seq_categories`, with its code, name and set (by id or code), and the classification
refers to it by `primary_category_code`. A category's id is
`SeqCategory.derive_id(seq_category_set_code, code)`, the uuid5 of
`<set code>.<code>`, so a category created by an upload and the same category in
reference data get the same id. The code is used as given, case included.

`_verify_batch_seq_categories` resolves the set codes to set ids (and a set given only
by id to its code), derives the ids, and reads the
stored categories with the id, code or name of a batch category. Per batch category:

| Case | Result |
|---|---|
| Unknown set code or set id, a set id and code of different sets, or a given id that is not the derived one | Batch error (`7e3f0b58`, `3d0ca11d`) |
| The code is stored in the same set | Info `2b9d4c61`; the stored category is used, also when its name differs |
| The code is stored in another set, or the name is stored with another code | Batch error `5c1e7a92` |
| No match | Accepted: made pending |

Two new batch categories with the same name conflict (`99dc290b`); codes are unique by
model validation. A classification that refers to a new batch category must have a
protocol with that category's set; otherwise the classification fails (`71a4a25a`), and
with it its sample. A code that is neither stored nor in the batch fails the
classification (`ff4ff6db`), as before. The upsert creates the pending categories that a
parallel upload hasn't created meanwhile (same id, so the same category), each with
warning `391d12ff`. (Source: `gen_epix/seqdb/services/seq/upload_verify_batch_seq_categories.py`;
Source: `gen_epix/seqdb/services/seq/upload_upsert_batch.py`)

---

## 9. Adding an Upload

To add an upload for a new parent model:

1. **Payload.** Subclass `ParentForUpload` (set the class variables of §2 and add the parent,
   identifier and child fields), `BaseBatchForUpload`, `ParentUploadResult` and
   `BaseBatchUploadResult`. Add `ForUpload` versions of child models that need code links or
   identifiers.
2. **Command.** Subclass `Command` and `UploadBatchCommandMixin`, and set
   `BATCH_FOR_UPLOAD_CLASS`, `BATCH_FOR_UPLOAD_FIELD_NAME` and `BATCH_UPLOAD_RESULT_CLASS`.
   Give the roles that may upload permission `E` on it.
3. **Uploader.** Subclass `BatchUploader`, pass the command class and the app's
   `STORED_MODEL_FIELD_PROPS`, and override `verify_batch` and `upsert_batch` only to add
   app-specific steps around the base steps. Keep verification free of writes.
4. **Service and route.** Call the uploader from the service's command handler, and add the
   route under `/v1/upload/...` and the client mapping, as for the existing uploads.
5. **Tests.** Unit tests per uploader step, and an integration test of the whole upload on
   DICT and SQLite, directly and over HTTP, including `verify_only`, `on_exists`/`on_new` and
   `fail_batch_on_item_error=False`.

See [Extending the System](./08-Extending-the-System.md) for commands, RBAC rules and
routes in general.

---

## 10. Worked Example: SEQDB Protocols in a Sample Upload

A batch with a new assembly protocol, and a sample whose
sequence uses it:

```text
upload_batch(cmd)
│
├─ pending_link_objs = {}
│
├─ with uow:
│   ├─ verify_batch
│   │   ├─ 1. _verify_batch_protocols        decide about each batch protocol;
│   │   │                                    accepted ones -> pending_link_objs[Protocol]
│   │   ├─ 2. parent and child identifiers
│   │   ├─ 3. _verify_sample_children
│   │   │      └─ _verify_protocol           per Seq, SeqClassification, SeqProfile
│   │   │          ├─ verify_link_id         -> _get_link_id_code_maps (sees pending)
│   │   │          └─ protocol type check    -> _read_protocols        (sees pending)
│   │   └─ 4. _verify_sample_refdata
│   │          └─ profile checks             -> _read_protocols        (sees pending)
│   │
│   ├─ verify_only or verification failed -> return; pending lived only in memory
│   │
│   └─ upsert_batch
│       ├─ _create_sample_refdata
│       │   ├─ _create_batch_protocols       pending -> stored (CREATE_SOME)
│       │   └─ alleles
│       ├─ parents and children              the sequence now links to a stored protocol
│       └─ _update_profile_distances         sees the new protocol (same session)
```

(Source: `gen_epix/seqdb/services/seq/upload.py#L37-L84`)

**Step 1, `_verify_batch_protocols`.** The set codes of the batch protocols are resolved to
set ids first; an unknown set code is batch error `b318eb37`. Then one query reads the
stored protocols that match any batch protocol by id, by code or by git commit hash. Per
batch protocol:

| Situation | Result |
|---|---|
| A stored protocol is the same protocol | Info `0f91a012`; not made pending, since the stored one is found anyway |
| A stored protocol matches by id, by code, or by protocol type, git commit hash and set, but differs | Batch error `963202a5` |
| No match | Accepted: made pending. Info `d4278ece` if no child references it |

Two new batch protocols with the same code, or the same protocol type, git commit hash and
set, also conflict (`963202a5`), as in the protocol CRUD service. If any batch protocol is
rejected, none is made pending, and the batch error stops the whole batch. Callers must
enforce any authorization or lineage rules for caller-supplied protocol codes. (Source:
`gen_epix/seqdb/services/seq/upload_verify_batch_protocols.py`)

**Upsert, `_create_batch_protocols`.** The pending ids are read again: a parallel upload may
have created some since verification. Those are skipped if they are the same protocol, by
the same fields as in verification. Otherwise they conflict (`963202a5`), since the sample
data was verified against the pending protocol: the upsert stops before any sample data is
written and the batch rolls back. The rest are created with `CREATE_SOME`, and info
`a04e0236` gives the count. If a parallel upload still creates one in between, the create
fails, the batch rolls back, and a retry skips it. (Source:
`gen_epix/seqdb/services/seq/upload_upsert_batch.py#L52-L116`; Source:
`gen_epix/seqdb/services/seq/upload.py#L60-L84`)

**Distances.** The distance calculation at the end of the upsert opens its own
`repository.uow()`. With an SA repository a nested unit of work reuses the session of the
active one, so it reads the protocols created earlier in the same upload. (Source:
`gen_epix/fastapp/repositories/sa/repository.py#L434-L454`; Source:
`gen_epix/seqdb/services/seq/calculate_seq_distance.py#L239-L273`)

---

## Evidence Sources

- `gen_epix/commondb/domain/command/base.py#L67-L125`
- `gen_epix/commondb/domain/model/upload.py#L42-L1238`
- `gen_epix/commondb/services/upload.py#L30-L2500`
- `gen_epix/fastapp/model.py#L619-L640`
- `gen_epix/seqdb/services/seq/upload.py#L20-L97`
- `gen_epix/seqdb/domain/model/seq/upload.py#L55-L1090`
- `gen_epix/seqdb/services/seq/upload_verify_batch_protocols.py#L1-L379`
- `gen_epix/seqdb/services/seq/upload_verify_batch_seq_categories.py`
- `gen_epix/seqdb/services/seq/upload_upsert_batch.py#L15-L116`
- `gen_epix/casedb/services/case/upload.py#L37-L613`
- `gen_epix/omopdb/services/omop/upload.py#L21-L130`
- `gen_epix/fastapp/repositories/sa/repository.py#L434-L454`
