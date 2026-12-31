"""Names that are intentionally load-bearing public Protocol parameters."""

# These names are keyword-callable parts of the repository contracts.  Their
# implementations land in adapters, so static analysis cannot yet see their
# use.  Renaming them with a leading underscore would silently change the API.
after_agent_id: object = None
after_version_id: object = None
after_server_id: object = None
after_sequence: object = None
target_url: object = None
drift_id: object = None
repair_id: object = None
contextual: object = None
run_ref: object = None
# type_ref is the wire shape of the not-served ontology tools: the schema
# declares the parameter and the body refuses, so the name carries the
# wire, never the body (as contextual does for the retired ingest tools).
type_ref: object = None
_ = (
    after_agent_id,
    after_version_id,
    after_server_id,
    after_sequence,
    target_url,
    drift_id,
    repair_id,
    contextual,
    run_ref,
    type_ref,
)
