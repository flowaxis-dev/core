"""Local CI recovery drill only. No credentials or live issuance interfaces."""
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import secrets
import sqlite3

from offline.archive import _decode
from offline.guard import verify_armor
from offline.reconciliation import SEATS, reconcile
from offline.references import receipt
from offline.transfer import Transfer
from offline.witness import append_only, key_id

ENROLL = "flowaxis-ci-drill-enroll-v1"
ACCEPT = "flowaxis-ci-drill-accept-v1"
RESUME = "flowaxis-ci-drill-resume-v1"
PROBE = "flowaxis-ci-drill-probe-v1"
ROSTER = (*SEATS, "keeper-1", "keeper-2")


def _encode(*fields):
    return json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("ascii")


def proposal(incident, target, roster, approvers, *, ledger=None):
    """Recheck the complete incident, never a caller-supplied summary."""
    frozen = reconcile(**incident)
    if not re.fullmatch("[0-9a-f]{64}", target) or target == frozen.identity:
        raise ValueError("fresh simulation identity required")
    custody = incident["custody"]
    trust = incident["trust"]
    policy = json.loads(_decode(json.loads(incident["data"])[0]))
    previous = [incident["operator"], custody.witness, *custody.guardians, *incident["keepers"],
                *trust["reviewers"].values(), *policy["custodians"].values()]
    previous.extend(change.successor for change, _ in custody.checkpoints if change is not None)
    excluded = trust["revoked"] | {key_id(k) for k in previous}
    roles = dict(zip(ROSTER, map(key_id, roster), strict=True))
    reviewers = [key_id(key) for key in approvers]
    keys = set(roles.values()) | set(reviewers)
    if len(reviewers) != 2 or len(keys) != len(ROSTER) + 2 or keys & excluded:
        raise ValueError("fresh independent drill keys required")
    fields = (ENROLL, asdict(frozen), target, roles, reviewers)
    if ledger is None:
        return _encode(*fields)  # Historical verification only.
    if not isinstance(ledger, Ledger) or not re.fullmatch("[a-f0-9]{64}", ledger.identity):
        raise ValueError("supervisor anchor required")
    return _encode(*fields, ledger.identity)


@dataclass(frozen=True)
class Ledger:
    path: Path
    anchor: Path
    identity: str
    custody: Path | None = None
    expected_tip: str | None = None
    transfer: Transfer | None = None


def _delivery(db, ledger):
    rows = db.execute("SELECT seq,tip FROM keeper.receipts ORDER BY seq DESC LIMIT 2").fetchall()
    seq, tip = rows[0]
    return ledger.identity, seq, rows[1][1] if len(rows) > 1 else None, tip


def _send(ledger, action, delivery):
    request = (action, *delivery)
    if ledger.transfer.exchange(*request) != request:
        raise ValueError("incorrect custody acknowledgement")


def _state(db):
    # Commit every logical row, including challenges and consumed receipts.
    queries = ("SELECT type,name,sql FROM main.sqlite_schema ORDER BY type,name",
               "SELECT identity FROM main.enrollment_scope",
               "SELECT id,hex(pins) FROM main.authority ORDER BY id",
               "SELECT source,target,digest,hex(challenge) FROM main.enrollments ORDER BY source",
               "SELECT digest,hex(result) FROM main.probes ORDER BY digest")
    return receipt(_encode(*(db.execute(q).fetchall() for q in queries)))


def _checkpoint(db):
    digest = _state(db)
    seq = db.execute("INSERT INTO supervisor.states(digest) VALUES (?)", (digest,)).lastrowid
    previous = db.execute("SELECT tip FROM keeper.receipts ORDER BY seq DESC LIMIT 1").fetchone()
    identity, = db.execute("SELECT identity FROM main.enrollment_scope").fetchone()
    tip = _link(identity, seq, previous[0] if previous else None, digest)
    db.execute("INSERT INTO keeper.receipts VALUES (?,?)", (seq, tip))


def _link(identity, seq, previous, digest):
    return receipt(_encode("flowaxis-drill-custody-v1", identity, seq, previous, digest))


def _verify_history(db, ledger):
    states = db.execute("SELECT seq,digest FROM supervisor.states ORDER BY seq")
    receipts = db.execute("SELECT seq,tip FROM keeper.receipts ORDER BY seq")
    tip = None
    for seq, (index, digest) in enumerate(states, 1):
        tip = _link(ledger.identity, seq, tip, digest)
        if index != seq or receipts.fetchone() != (seq, tip):
            raise ValueError("supervisor diverges from custody")
    if receipts.fetchone() or (ledger.expected_tip is not None and tip != ledger.expected_tip):
        raise ValueError("drill diverges from retained custody receipt")


def custody_tip(path):
    """Read only the custodian file for detached retention after a confirmed commit."""
    with closing(sqlite3.connect(_uri(path, "ro"), uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        row = db.execute("SELECT tip FROM receipts ORDER BY seq DESC LIMIT 1").fetchone()
        if not row or not re.fullmatch("[0-9a-f]{96}", row[0]):
            raise ValueError("invalid custody receipt")
        return row[0]


def _uri(path, mode):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing drill database")
    return path.resolve().as_uri() + "?mode=" + mode


@contextmanager
def _transaction(ledger, *, create=False, write=False, recover=False, reserved=False, nonce=None):
    if not isinstance(ledger, Ledger):
        raise ValueError("supervisor anchor required")
    if reserved and (not write or ledger.transfer is None):
        raise ValueError("independent reservation required")
    if ledger.transfer is not None and (ledger.identity != ledger.transfer.identity or ledger.custody is None):
        raise ValueError("foreign receipt scope")
    if ledger.custody is None:
        if write or recover or ledger.expected_tip is not None:
            raise ValueError("custody required")
    elif ledger.custody.resolve().parent in (ledger.path.resolve().parent, ledger.anchor.resolve().parent):
        raise ValueError("separate custody directory required")
    mode = "rw" if write or recover else "ro"
    with closing(sqlite3.connect(_uri(ledger.path, mode), uri=True)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("ATTACH DATABASE ? AS supervisor", (_uri(ledger.anchor, mode),))
        schemas = ["main", "supervisor"]
        if ledger.custody is not None:
            db.execute("ATTACH DATABASE ? AS keeper", (_uri(ledger.custody, mode),))
            schemas.append("keeper")
        for schema in schemas:
            if db.execute(f"PRAGMA {schema}.journal_mode").fetchone() != ("delete",):
                raise ValueError("rollback journals required")
            if write:
                db.execute(f"PRAGMA {schema}.synchronous=FULL")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if not create:
            if db.execute("SELECT identity FROM main.enrollment_scope").fetchall() != [(ledger.identity,)]:
                raise ValueError("foreign drill ledger")
            tip = db.execute("SELECT digest FROM supervisor.states ORDER BY seq DESC LIMIT 1").fetchone()
            if tip != (_state(db),):
                raise ValueError("drill ledger diverges from supervisor")
            guarded = db.execute("SELECT 1 FROM pragma_table_info('enrollment_scope') WHERE name='guarded'")
            if guarded.fetchone() is None:
                if ledger.custody is not None:
                    raise ValueError("legacy drill is inspection-only")
            elif ledger.custody is None:
                raise ValueError("custody required")
            else:
                _verify_history(db, ledger)
                bound = db.execute("SELECT 1 FROM main.sqlite_schema WHERE name='external_transfer'").fetchone()
                if bool(bound) != (ledger.transfer is not None):
                    raise ValueError("unexpected transfer profile")
                if ledger.transfer and not recover and not reserved:
                    _send(ledger, "check", _delivery(db, ledger))
        yield db
        if write:
            _checkpoint(db)
        if ledger.transfer and (write or recover):
            delivery = _delivery(db, ledger)
            if reserved:
                # Read-only comparison can never create or replace a reservation.
                _send(ledger, "reserved", delivery)
            elif write:
                _send(ledger, "prepare", delivery if nonce is None else (*delivery, nonce))
    # Returning a challenge or result requires the custodian's durable acknowledgement.
    if ledger.transfer and (write or recover):
        _send(ledger, "confirm", delivery)


def _decision_pins(approvers):
    pins = tuple(key_id(k) for k in approvers)
    if len(pins) != 2 or len(set(pins)) != 2:
        raise ValueError("two decision keys required")
    return pins


def provision(path, approvers, *, anchor, custody, transfer=None):
    """Retain the returned identity and anchor location outside ledger backups."""
    pins = _decision_pins(approvers)
    if path.resolve() == anchor.resolve() or anchor.exists():
        raise ValueError("fresh separate supervisor database required")
    if custody.exists() or custody.resolve().parent in (path.resolve().parent, anchor.resolve().parent):
        raise ValueError("fresh separate custody directory required")
    identity = transfer.identity if transfer else secrets.token_hex(32)
    ledger = Ledger(path, anchor, identity, custody, transfer=transfer)
    path.touch(exist_ok=False)
    anchor.touch(exist_ok=False)
    custody.touch(exist_ok=False)
    return _initialize(ledger, pins, reserved=False)


def reconcile_provision(ledger, approvers):
    """Finish only a reserved bootstrap on its original empty files."""
    if ledger.expected_tip is not None:
        raise ValueError("initial reservation has no previous tip")
    return _initialize(ledger, _decision_pins(approvers), reserved=True)


def _initialize(ledger, pins, *, reserved):
    with _transaction(ledger, create=True, write=True, reserved=reserved) as db:
        if reserved and any(db.execute(f"SELECT 1 FROM {name}.sqlite_schema").fetchone()
                            for name in ("main", "supervisor", "keeper")):
            raise ValueError("initial files must be empty")
        if ledger.transfer:
            db.execute("CREATE TABLE external_transfer(version INTEGER)")
        db.execute("CREATE TABLE supervisor.states(seq INTEGER PRIMARY KEY, digest TEXT NOT NULL)")
        db.execute("CREATE TABLE keeper.receipts(seq INTEGER PRIMARY KEY, tip TEXT NOT NULL)")
        db.execute("CREATE TRIGGER keeper.receipts_insert BEFORE INSERT ON receipts "
                   "WHEN NEW.seq != (SELECT count(*) + 1 FROM receipts) "
                   "BEGIN SELECT RAISE(ABORT, 'unexpected custody sequence'); END")
        for event in ("UPDATE", "DELETE"):
            db.execute(f"CREATE TRIGGER keeper.receipts_{event} BEFORE {event} ON receipts "
                       "BEGIN SELECT RAISE(ABORT, 'immutable receipt'); END")
            db.execute(f"CREATE TRIGGER supervisor.states_{event} BEFORE {event} ON states "
                       "BEGIN SELECT RAISE(ABORT, 'immutable checkpoint'); END")
        db.execute("CREATE TABLE enrollment_scope(identity TEXT PRIMARY KEY, guarded INTEGER DEFAULT 1 CHECK(guarded=1))")
        db.execute("INSERT INTO enrollment_scope(identity) VALUES (?)", (ledger.identity,))
        db.execute("CREATE TABLE authority(id INTEGER PRIMARY KEY CHECK(id=1), pins BLOB NOT NULL)")
        db.execute("INSERT INTO authority VALUES (1,?)", (_encode(*pins),))
        append_only(db, "authority", "id")
        db.execute("CREATE TABLE enrollments(source TEXT PRIMARY KEY, target TEXT UNIQUE, "
                   "digest TEXT UNIQUE, challenge BLOB NOT NULL)")
        db.execute("CREATE TABLE probes(digest TEXT PRIMARY KEY, result BLOB NOT NULL)")
        append_only(db, "enrollments", "source")
        append_only(db, "probes", "digest")
    return ledger


def recover_provision(ledger, approvers):
    """Reconcile only a committed initial checkpoint with its preassigned operator identity."""
    if ledger.transfer is None:
        raise ValueError("transfer required")
    with _transaction(ledger, recover=True) as db:
        _authorize(db, approvers)
        if _delivery(db, ledger)[1] != 1:
            raise ValueError("drill already advanced")
    return ledger


def _authorize(db, approvers):
    pins = _encode(*(key_id(k) for k in approvers))
    if db.execute("SELECT pins FROM authority WHERE id=1").fetchone() != (pins,):
        raise ValueError("unexpected decision keys")


def _verify(message, keys, signatures, domain):
    for key, signature in zip(keys, signatures, strict=True):
        verify_armor(message, signature, key, domain)


def enroll(path, incident, target, roster, approvers, approvals, acceptances, *, reserved=False):
    roster, approvers = tuple(roster), tuple(approvers)
    message = proposal(incident, target, roster, approvers, ledger=path)
    _verify(message, approvers, approvals, ENROLL)
    _verify(message, roster, acceptances, ACCEPT)
    source = incident["trust"]["identity"]
    digest = receipt(message)
    nonce = None if reserved else secrets.token_hex(32)
    with _transaction(path, write=True, reserved=reserved, nonce=nonce) as db:
        _authorize(db, approvers)
        if db.execute("SELECT 1 FROM enrollments WHERE source IN (?,?) OR target IN (?,?)",
                      (source, target, source, target)).fetchone():
            raise ValueError("drill identity already used")
        if reserved:
            identity, seq, _, previous = _delivery(db, path)
            nonce = path.transfer.exchange("nonce", identity, seq+1, previous, None)
            if not isinstance(nonce, str) or not re.fullmatch("[a-f0-9]{64}", nonce):
                raise ValueError("invalid enrollment nonce")
        challenge = _encode(RESUME, digest, nonce, "synthetic-check-only", path.identity)
        db.execute("INSERT INTO enrollments VALUES (?,?,?,?)", (source, target, digest, challenge))
    return challenge


def _validate(challenge, digest, identity):
    fields = json.loads(challenge)
    if (not isinstance(fields, list) or len(fields) != (4 if identity is None else 5) or fields[:2] != [RESUME, digest]
            or not re.fullmatch("[0-9a-f]{64}", fields[2]) or fields[3] != "synthetic-check-only"
            or (identity is not None and fields[4] != identity)):
        raise ValueError("unexpected drill challenge")


def _result(challenge, digest, target, roster, approvers, releases, proofs, identity):
    _validate(challenge, digest, identity)
    _verify(challenge, approvers, releases, RESUME)
    _verify(challenge, roster[:2], proofs, PROBE)
    return _encode(PROBE, target, digest, receipt(challenge), "simulated", "source-frozen")


def simulate(path, incident, target, roster, approvers, releases, proofs, *, reserved=False):
    """Consume the persisted challenge once after independent release and a two-role probe."""
    roster, approvers = tuple(roster), tuple(approvers)
    digest = receipt(proposal(incident, target, roster, approvers, ledger=path))
    with _transaction(path, write=True, reserved=reserved) as db:
        _authorize(db, approvers)
        row = db.execute("SELECT challenge FROM enrollments WHERE digest=?", (digest,)).fetchone()
        if not row or db.execute("SELECT 1 FROM probes WHERE digest=?", (digest,)).fetchone():
            raise ValueError("missing or consumed drill enrollment")
        challenge = row[0]
        result = _result(challenge, digest, target, roster, approvers, releases, proofs, path.identity)
        db.execute("INSERT INTO probes VALUES (?,?)", (digest, result))
    return result


@contextmanager
def _reader(path, recover):
    if isinstance(path, Ledger):
        with _transaction(path, recover=recover) as db:
            yield db
    else:
        # Closed pre-anchor fixtures support pinned inspection only.
        with closing(sqlite3.connect(_uri(path, "ro"), uri=True)) as db:
            db.execute("BEGIN")
            if db.execute("SELECT 1 FROM sqlite_schema WHERE name='enrollment_scope'").fetchone():
                raise ValueError("supervisor anchor required")
            yield db


def recover(path, incident, target, roster, approvers, approvals, acceptances,
            releases=(), proofs=()):
    """Read a pending challenge or a verified completed result without a second transition."""
    if not isinstance(path, Ledger):
        raise ValueError("supervisor anchor required")
    return _read(path, incident, target, roster, approvers, approvals, acceptances, releases, proofs, recover=True)


def inspect(path, incident, target, roster, approvers, approvals, acceptances, releases, proofs,
            *, expected_result):
    """Read a completed drill using the independently retained result digest."""
    result = _read(path, incident, target, roster, approvers, approvals, acceptances, releases, proofs)
    if json.loads(result)[0] != PROBE or receipt(result) != expected_result:
        raise ValueError("missing or stale drill receipt")
    return result


def _read(path, incident, target, roster, approvers, approvals, acceptances, releases, proofs, *, recover=False):
    roster, approvers = tuple(roster), tuple(approvers)
    message = proposal(incident, target, roster, approvers, ledger=path if isinstance(path, Ledger) else None)
    _verify(message, approvers, approvals, ENROLL)
    _verify(message, roster, acceptances, ACCEPT)
    digest = receipt(message)
    with _reader(path, recover) as db:
        _authorize(db, approvers)
        row = db.execute("SELECT challenge,result FROM enrollments LEFT JOIN probes USING(digest) "
                         "WHERE digest=? AND source=? AND target=?",
                         (digest, incident["trust"]["identity"], target)).fetchone()
    if not row:
        raise ValueError("missing drill enrollment")
    if row[1] is None:
        if not isinstance(path, Ledger):
            raise ValueError("legacy drill is inspection-only")
        _validate(row[0], digest, path.identity)
        return row[0]
    identity = path.identity if isinstance(path, Ledger) else None
    if row[1] != _result(row[0], digest, target, roster, approvers, releases, proofs, identity):
        raise ValueError("inconsistent drill receipt")
    return row[1]
