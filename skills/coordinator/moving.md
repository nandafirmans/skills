# Moving the coordinator

"Start", "Delegate", "Models" and "Usage" mean the sections of `SKILL.md`.

## Move

Usage says when to move and to which kind. Tasks that wait for the user move along: the popup sends their answers to the new coordinator.

1. Bring the task list up to date, and write what only this conversation holds (the user's decisions and preferences, promises, what each running worker was told) to a new file in `/tmp`.
2. Create a tab in your workspace and folder, labelled as in Start step 3, and start the new one there: `herdr agent start coordinator-<n> --kind <omp|claude> --pane <pane-id> -- <its Models arguments>`.
3. Send it `herdr agent prompt coordinator-<n> "<command> take over from $HERDR_PANE_ID, note: <file>"`, where `<command>` is `/skill:coordinator` for `omp` and `/coordinator` for `claude`. Only this command at the start of a prompt turns on its guard and reminder.
4. When `task.py list` shows its pane on your open tasks, or it reports ready with none open, stop your background waits, tell the user which tab to go on in and that the new coordinator closes this one, label your pane and tab `old coordinator` as your last command, and stop. Do not close your own tab. It now owns the tasks and the workers. If it does not start, say so, keep your label and stay.
5. **The new coordinator closes the old one** without asking, once it has read the note, `task.py list` shows no open task on the old pane, and no live worker's `boss` token is that pane. Run this in the background and end the turn, because the old one finishes only after you report ready:

   ```sh
   timeout 600 sh -c 'until herdr pane get "$1" | grep -q "old coordinator"; do sleep 5; done' _ <old pane> &&
   herdr agent wait <old pane> --until idle --until done --timeout 300000 >/dev/null && echo "old coordinator is finished"
   ```

   When it prints that, close the old one, by `herdr tab close <tab-id>` when it is alone in its tab and `herdr pane close <pane-id>` otherwise, and tell the user in one line. If it fails or the old one is blocked, leave it open and say why.

## Take over

In Start step 4, run `task.py start --from <pane>` instead of a plain `start`. It makes that coordinator's open tasks yours. Read the note you were given, and make every worker whose `boss` token in `herdr agent list` is that pane yours, by labelling it again as under Delegate, also one no task names. Run `herdr agent wait <name>; task.py report <name>` in the background on each one still working. Then follow Usage for those workers. Then finish Start, and close the old coordinator as in step 5 under Move.
