# Projects: several orders at once, each with its parts and counts (proposal 2026-12-08)

A wish from an operator on a farm, 2026-12-07: when a farm has several hundred printers, running many orders at the same time and keeping track of each becomes the hard part. The wish is a level above the single print:

- **A project** stands for one order. It has a name, the order's number in the farm's own order system, a priority and perhaps a due date.
- **A part** belongs to a project. It has a count to make and a sliced file per printer model.
- **The flow:** the operator makes a printer ready and marks it "ready". The farm starts the next job on it by itself. After the print the operator clears the plate and marks the printer "ready" (the print was good) or "failed" (everything else).

This is a proposal for discussion. Nothing is built. It is the roadmap's P10 "Orders and traceability", cut into steps that can be used one at a time.

## What the app has today

| Asked for | Today |
|---|---|
| The farm starts the next job on a ready printer | Yes. A request with "Any free printer" starts on the first printer of the model that is free and passes the safeguards ([queue-and-start.md](../features/queue-and-start.md)) |
| A count per part | Partly. A request has a number of copies. It counts **started** jobs, not good parts |
| One file per printer model | Yes. One part sliced for several models or nozzles is one card in the archive (`files.group_id`), and a request uses every version as an alternative |
| "Ready" after the plate is cleared | Partly. The safeguards hold a printer back after a failed, cancelled or unclear job, and a new send or a confirmation releases it. There is no single "ready" button that means the same in every case |
| "Failed" for a print that finished but is not usable | No. The app knows what the printer reported (finished, failed, cancelled), not whether the part is good |
| Orders, with priority between them | No. Requests are in one list, in the order they were made or moved by hand |
| The order's number, and which prints belong to it | No |

So the starting by itself is there. What is missing is the level above the request, a count of **good** parts, and an order between projects.

## Proposal, in three steps

Each step is of use alone, and a farm that does not want projects sees none of it: the whole thing is a feature under Settings › Features, off by default.

### Step 1: projects that group and count (M)

- **Project:** name, an optional reference (free text, for the number in the farm's own order system), a note, state (open, done, cancelled).
- **Part:** a card from the archive and a wanted count.
- **Printing a part** makes ordinary requests, marked with the part. Nothing in the queue or the start rules changes.
- **The project page** shows per part: wanted, waiting, printing, finished and failed, and what is left. The Jobs page can be filtered by project.
- **Counting:** a job the printer reports as finished counts as made. A job that failed or was cancelled does not, and the part shows one more left. "Print the rest" queues what is left.

New tables `projects` and `project_parts`, and one column on `print_requests`. No change to what is sent to a printer.

### Step 2: good or not, said by a person (S–M)

- When a print from a project has finished, the tile and Attention ask one question: **good** or **not usable**.
- "Not usable" takes the job out of the count, so the part shows one more left.
- Until someone answers, the job counts as made and is marked "not checked", so that a busy shift is not stopped by the question.

This is the "ready" and "failed" of the wish. Whether the answer also releases the printer for the next start is the first open question below.

### Step 3: order between projects (M)

- A project has a priority (low, normal, high, urgent) and an optional due date.
- The queue takes requests by project priority first, then due date, then the order they were made. Requests outside a project keep today's order and count as "normal".
- Moving a request by hand still works inside its priority.

This is the only step that changes which job starts first, so it needs its own trial in the simulator with several projects competing for the same model.

## Not in the proposal

- **Fetching orders from an order system.** The reference is a text the operator types. An import (a file, or an interface) can come later when the fields have settled.
- **Automatic re-queueing of a failed copy.** Step 1 shows what is left and offers "Print the rest". Whether the app should queue it by itself is the second open question.
- **Traceability per physical part** (which spool, which printer, which operator, for a serial number). The jobs already hold printer, file, time and who sent; a report per project can be built on that later.

## Open questions

1. **What does "ready" release?** Today a printer is free when it is idle, has no error and no hold. Should the answer "good" or "not usable" be required before the next job starts on that printer, or only be a record? Required is safer for the plate; a record keeps the farm moving when nobody answers.
2. **A failed copy:** queue a new one by itself, or wait for "Print the rest"? By itself can waste filament when the cause is the file.
3. **One project, many models:** when a part has files for two models, may the farm mix them freely, or does the project say how many on each?
4. **Priority and fairness:** may an urgent project take every free printer of a model, or should a share be kept for the others?
5. **Done:** is a project done when every part has its count of good parts, or when a person closes it?
6. **The reference:** is one text enough, or are there fields the order system needs back (customer, delivery date, a link)?

## Scale

The wish names 500 printers and more. What is measured: a simulated farm of 96 printers, and the queue with a year of history (220 000 requests and jobs, 300 waiting) in 5 ms per round ([queue-and-start.md](../features/queue-and-start.md)). 500 printers is not measured, in the simulator or on a farm. Step 3 adds a sort over open requests only, which the existing index covers; the count per part in step 1 needs an index of its own and a measurement with many projects before it is called done.
