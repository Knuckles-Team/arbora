# Who may approve

The engine holds the question and the groups; this file is the arbora side.

Provider: medulla MEDULLA-IDENTITY-R774
Provider: medulla MEDULLA-IDENTITY-R775
Provider: medulla MEDULLA-IDENTITY-R776
Consumer: arbora ARBORA-IDENTITY-R036
Provider: arbora ARBORA-IDENTITY-R036
Consumer: overstory OVERSTORY-IDENTITY-R012
Consumer: axil AXIL-CLIENT-R028
Consumer: tuig TUIG-RUNTIME-R024
Consumer: understory UNDERSTORY-SURFACES-R042
Consumer: arbora ARBORA-IDENTITY-R035
Consumer: arbora ARBORA-IDENTITY-R034
Provider: arbora ARBORA-IDENTITY-R034
Consumer: overstory OVERSTORY-IDENTITY-R011
Consumer: axil AXIL-CLIENT-R027
Consumer: tuig TUIG-RUNTIME-R023
Consumer: understory UNDERSTORY-SURFACES-R041

## Wire shape

- `identity.owner_approvers.get` answers `{state, groups: [{group_id, scopes, approves}], list_digest, question}`; `question` and `approves` are the texts that every client shows.
- `identity.owner_approvers.choose` takes `{choice, list_digest}` and answers `{state, groups}`.
- `identity.groups.set_members` answers `pending: [{action_id, principal_id, change}]` and `notice` for a group of an approver scope.

## Refusal codes

- `IDENTITY_APPROVER_CHANGE_UNAPPROVED`: a member of an approver group changes only through an approved request.
- `REAUTH_REQUIRED`: the first member of `access-approvers` needs a fresh second factor of the administrator.
- `IDENTITY_OWNER_CHOICE_ANSWERED`: the question was answered before.
- `IDENTITY_OWNER_NOT_SOLE`: another active person exists, or the caller is not a person acting for itself.
- `IDENTITY_OWNER_REAUTH_REQUIRED`: the session has no second factor of the last 300 seconds.
- `IDENTITY_OWNER_LIST_CHANGED`: the list changed since it was read.
- `SCOPE_DENIED`: the caller lacks the scope of the operation.

## Authoritative types

`OwnerApproverState` and `OwnerApproverChoiceRequest` of the engine.

## Test vectors

`tests/identity/test_owner_approver_choice_served.py::test_the_first_owner_answers_once_for_all_approver_groups`.
