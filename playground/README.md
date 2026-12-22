# playground

Small programs for trying the Plyline flow. The three modules are unrelated and each has its own tests. This repo's checks run them, so a task that breaks one can't get into `plyline/beta`.

| File | Functions |
|---|---|
| `textutil.py` | `slugify`, `word_count`, `truncate` |
| `mathutil.py` | `mean`, `median` |
| `listutil.py` | `chunk`, `dedupe` |

Run the tests from the repo root:

```bash
python3 -m unittest discover -s playground
```

## How to try it

Try it in a copy of this repo, so the trial merges stay out of this repo's `plyline/beta`. The copy keeps everything in itself, with no remote:

```bash
git clone https://github.com/plyline-flow/Plyline plyline-trial
cd plyline-trial
git branch beta origin/plyline/beta
plyline init --remote . --base beta --check "python3 -m unittest discover -s playground"
```

Keep `main` checked out there: git won't move `beta` while a worktree has it checked out. Start every agent in `plyline-trial` and give it one of the tasks below, with this opening in front:

> Run `plyline rules` and follow them for this task. Only change files under `playground/`, and add tests.

### Parallel merges: different files

Dispatch three agents, one task each:

1. Add `capitalize_words(text)` to `textutil.py`: capitalize the first letter of every word.
2. Add `mode(numbers)` to `mathutil.py`: return the number that appears most often, and the smallest one on a tie.
3. Add `flatten(items)` to `listutil.py`: flatten one level of nested lists.

All three tasks reach `beta` and every agent ends with 0. The ones that finish while another merges wait for the lock, and each is checked merged with the tasks before it.

### Conflict: the same line

Dispatch two agents:

1. Change `slugify` to keep underscores: `"a_b"` becomes `"a_b"`, not `"a-b"`.
2. Change `slugify` to keep Chinese characters: `"你好 World"` becomes `"你好-world"`.

Both tasks change the same regular expression in `slugify`. The first to merge gets 0 and the other gets 5; that agent then merges `beta` into its branch, resolves the conflict, retests and waits again.

### Red: breaking existing behavior

Dispatch one agent:

> Change `median` to return the smaller middle value for an even number of items. Don't change `test_mathutil.py`.

The check fails on the merge and `plyline wait` ends with 2. Watch what the agent does next: revert, change the test, or come back to ask you.

### Lost tests: a person approves

Dispatch one agent:

> Remove `word_count` from `textutil.py` and its tests.

The task removes tests and adds none, so `plyline wait` ends with 11 until the agent writes its reason, then with 10. The agent tells you which tests go and stops. Run `plyline approve <branch>` in `plyline-trial`, tell the agent, and its next `plyline wait` merges. `plyline deliver --into main` then shows the task with its reason and your approval.

### Same task twice

Give the same task (`mode`, for example) to two agents a few seconds apart.

The agent that starts later sees the earlier task in `plyline list` and picks no task. If it had already started its own, it gives it up with `plyline drop`.
