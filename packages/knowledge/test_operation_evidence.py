"""Frozen development controls; expectations precede the implementation."""
import pytest
from packages.knowledge.operation_evidence import assess_operations

@pytest.mark.parametrize("query,source,expected", [
    ("Where are failures persisted to a database?", "logger.info(error);", "insufficient"),
    ("Where are failures persisted to a database?", "await ledger.insertRow(failure);", "partial"),
    ("Where are errors sent to a remote service?", "fn wrap<T: Send + Sync>(error: T) {}", "insufficient"),
    ("Where are errors sent to a remote service?", "client.post(endpoint, error);", "partial"),
    ("Where are classes generated from annotations?", "class Double extends Stub {}", "insufficient"),
    ("Where are classes generated from annotations?", "emitter.writeFile(output, renderClass(annotation));", "partial"),
    ("Where are events saved to a database?", "// database.insert(event);\nlogger.info(event);", "insufficient"),
    ("Where are events saved to a database?", "/* database.insert(event); */\nlogger.info(event);", "insufficient"),
    ("Where are classes generated from annotations?", "zone.runScoped(callback);", "insufficient"),
    ("Where are errors sent to a remote service?", "state.save(error);", "insufficient"),
    ("Where does persistence rehydrate values from storage?", "cache.get(key);", "partial"),
    ("Where is Ledger defined?", "class Ledger {}", "unscoped"),
    ("Where are invoices created and saved?", "await repository.insertDocument(id);", "unscoped"),
])
def test_frozen_operation_controls(query, source, expected):
    assert assess_operations(query, [{"snippet": source}])[0] == expected


def test_combines_delivered_candidates_without_inventing_calls():
    files = [{"snippet": "logger.info(event);"}, {"snippet": "store.insertRow(event);"}]
    assert assess_operations("Where are events persisted to a database?", files)[0] == "partial"


def test_documented_example_does_not_establish_implementation():
    assert assess_operations("Where are events saved to a database?",
        [{"path": "guide.md", "snippet": "db.insert(event);"}])[0] == "insufficient"
