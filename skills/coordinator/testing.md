# Testing a change

For the coordinator. "Under Review" and "under Delegate" mean the sections of `SKILL.md`.

## Local test

Have the developer do it in this order, and never carry the change over as a patch:
1. Commit and push the fix branch in each repo and submodule the change touches, by the repo's rules, so that every app that loads a shared submodule can fetch it. Leave a parent's submodule pointer out of the commit unless the repo's rules want it in.
2. Look at the main checkout of each app to test, and at its submodules. If one has uncommitted changes, stop and ask; a moved submodule pointer alone does not count. Note the branch each one is on.
3. Remove the change's own worktrees once they are clean and pushed. The branches stay.
4. Check out the fix branch in those main checkouts, with the same submodule branch and commit in every app, also in an app where only the submodule changed.
5. Test the changed screens and flows in the browser on the running local app, as under Browser test. Skip this step only when the user says that they test it themselves, such as "I'll test" or "let me test"; "test it" means a worker does, and so does an unclear request.

Tell the user which branch each checkout was on, how to go back, and what the fix branch lacks compared with it.

## Browser test

Start the developer with the browser tools: `opencode`, which uses the user's signed-in Chrome, unless the user names another. When its `browse` tool says another extension's popup covers the page, one press of Escape clears it; put that in the brief. A server that answers is not a test. Put this in the brief:
- The checks to go through, from the plan or the request, each with the screen and what should be seen.
- Report every check as passed, failed or not tested, with the reason, and save screenshots to `/tmp` where the tools can; otherwise say what was seen.
- Use the user's signed-in browser in a new tab. Never type a password or other credential: when a sign-in is needed, stop and ask the user to do it.
- Ask before submitting, approving, sending, saving or deleting anything in the app.

One worker drives the browser at a time; the next one is `queued`. A worker without browser tools says so, and the checks go to a developer that has them. The developer fixes what fails and tests those checks again. Its results and screenshots go to the reviewer, as under Review. Then set the task to `needs-you` with only the checks that are left and why each needs the user, not the whole plan.
