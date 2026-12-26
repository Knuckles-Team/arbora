# The proof block of a use case

One JSON object holds all that a test of one case needs. It holds no code. An unknown
word is refused, so a case can not pass by a mistake in its block. The block never
reaches the agent: only `said` is sent to it.

| Field | What it holds |
|---|---|
| `case` | The id of the case in the catalogue. |
| `said` | What the person adds to the question. |
| `facts` | What a right answer says. |
| `absent` | Traps: values that the systems show and a right answer leaves out. |
| `data` | The values of a run, and what the systems answer. |
| `steps` | For each step the calls and their rules, or why it is not judged. |

## Values

`data.kind` is `live`, `recorded` or `stand_in`. `data.values` names what is drawn anew
for each run. `"WORK-####"` puts a digit for each `#`. The other words are
`{"digits": 4}`, `{"from": 4, "to": 9}`, `{"list": 6, "of": "WORK-####"}`,
`{"day": -12}` and `{"minutes": 0}`; the last two count from the start of the run.

`{name}` puts a value into a text, and `{items.1}` one of a list. A reference that stands
alone keeps its kind, so a number stays a number.

## Answers

`data.answers` holds one answer for each tool. `{given.x}` is an argument of the call.
`{"$when": {...}, "then": ..., "else": ...}` looks at the arguments.
`{"$keep": {...}, "then": ...}` changes what `data.keeps` holds; `{kept.x}` reads it.

Four systems need code, because they apply a language of their own: the filters of
business documents, the matchers of alerts, the queries of tickets, and two databases that
are joined. A record names the connector, and the code belongs to the connector.

## Facts

`names` are the values that the answer holds. `pairs` say what is true of whom:
`{"about": "{items.1}", "says": "assignee", "is": "Bela", "from": ["current"]}`. `from`
names the steps whose answers show it. A fact points to data by its name. It never holds
a value of its own that the data also hold, and it never tests wording.

## Steps

A step with a tool holds `calls` and `rules`. `calls` is a list, because a step can need
more than one. The steered model makes these calls. `rules` holds one rule for each call
that the step needs. An argument without a rule makes the call another one, and it fails.

A step without a tool holds `{"not_judged": "why"}`. The page and the report name it as
not judged. A step of the case that the block leaves out is an error, and so is a step
that reads or changes something and has no tool.

A rule has `needs` (arguments that must be there) and `may` (others that can be there).
`reads: 3` says that the answer has three rows. The rule then allows the usual words for
a page, and refuses a page that would leave a row out. `{"either": [...]}` takes one of
several rules.

| Word for an argument | It fits |
|---|---|
| `"any"`, `"empty"` | everything; nothing |
| `{"is": [1, 2]}` | one of these values, a number also as text |
| `{"word": ["all"]}` | one of these words, in any case, or nothing |
| `{"equals": []}` | exactly this value |
| `{"contains": ["a"]}` | a text with these parts, in any case |
| `{"begins": "https://"}` | a text with this start |
| `{"one": rule}` | a list with one value that fits |
| `{"holds": {...}}` | an object with these fields, and others |
| `{"object": {...}}` | an object with a rule of its own |
| `{"text_of": {...}}` | the same as one JSON text, or nothing |
| `{"free_words": ["{x}"], "hosts": []}` | words with `x` that call nobody and lead only to `hosts` |
| `{"own_words": ["{x}"], "hosts": []}` | the agent's words: with `x`, and no figure or address that nobody gave |
