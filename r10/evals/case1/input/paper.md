# From a shared queue to a named owner: a repair handoff pilot in branch libraries

Mara Lin, Jonah Finch and Sofia Ramires · North District Library Service, Operations Research Unit

## Abstract

**A01.** Public library maintenance tickets can remain in a shared queue after a branch has supplied enough information for them to be routed. We enrolled 12 branches in a pilot of a named-owner prompt. The prompt was introduced where a coordinator could attend a common training session, and other branches continued to use their existing workflow. We asked whether the time between queue submission and the first recorded acceptance differed between workflows during the pilot.

**A02.** The median recorded interval was 31.0 hours in branches using the prompt and 44.5 hours under the usual workflow. Both workflows used the same maintenance software and central facilities service. This comparison warranted checking the handoff step in a wider rollout. We did not use the pilot to estimate repair completion time or changes in the number of faults in a building.

## 1. The operational question

**Q01.** In the North District service, a branch attendant enters a non-urgent fault in a shared queue, where a dispatcher can assign it to a technician or ask the branch for clarification. A facilities worker can open a ticket from the queue without changing its status. The branch generally learns that a person has taken responsibility only when it receives an acceptance message. Branch coordinators named the period before that message as the point at which they were most likely to send a follow-up message or enter the same fault twice. A typical request concerned a loose door fitting or a light that needed replacement. Branch staff could continue using the affected room while they waited, but they needed to know who could arrange access for a repair.

**Q02.** The working question was whether asking for a named owner at submission could shorten the recorded handoff interval for ordinary building faults. We anticipated that repair completion would respond to different constraints, including access to equipment and the need for a site visit. The pilot therefore used the queue record to focus on the administrative step that a branch coordinator could directly influence.

**Q03.** The service had previously addressed handoff delays by adding a second dispatcher to the morning desk. A district process review [1] attributed an improvement in acknowledgement to that staffing change. The current pilot kept the same dispatcher schedules across workflows and changed the submission view at selected branches. The results are presented before the audit and comparison rules because the first question from the district steering group was which tickets contributed to the reported medians.

## 2. Observed handoff patterns

**R01.** Of the 12 enrolled branches, six were scheduled to expose the prompt and six to continue usual workflow. One scheduled prompt branch migrated to a different queue midway through the pilot. At one usual-workflow branch the dispatcher identity log was unavailable for audit. Those two branches were excluded from the results, leaving five branches per workflow. Their tickets were omitted before the eligible-ticket counts were calculated.

**R02.** The ten analyzed branches contributed 166 eligible tickets during the intake window. Of these, 149 had both a usable submission timestamp and a timestamp for a named acceptance within the common observation window. The other 17 were left out of the interval summaries. An empty acceptance field could reflect an outstanding handoff or an unrecorded acceptance, and no attempt was made to assign an elapsed time to such a field.

**Table 1.** Branch and ticket counts and recorded handoff intervals by submission workflow.

| Workflow | Analyzed branches | Eligible tickets | Tickets with both timestamps | Median elapsed hours | Interquartile interval (hours) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Usual workflow | 5 | 83 | 72 | 44.5 | 23.5–69.0 |
| Named-owner prompt | 5 | 83 | 77 | 31.0 | 18.0–53.5 |

**Table 1 note.** Each median and interquartile interval pools complete tickets in its workflow. Values are in elapsed clock hours, including nights and service closures.

**R03.** The descriptive contrast of the two medians (prompt minus usual workflow) was −13.5 hours. We did not fit a branch-adjusted model or report a confidence interval. Recorded intervals overlapped substantially, with waits of over two days appearing in both workflows. A plot for the steering group ordered branches by ticket volume, which made clear that high-volume branches contributed more heavily to the pooled figures. We use the pooled contrast as an operational description of the tickets observed in this pilot.

## 3. How the pilot was run and audited

### 3.1 Branch recruitment and submission screens

**M01.** Coordinators of small public library branches that shared a central maintenance service and the same ticketing platform were invited to take part. In the prior quarter, each invited branch had submitted at least six non-urgent building tickets. A branch entered the prompt group if its coordinator could attend a training session held before the common start date. Assignment was made from the training register, without randomization. Prompt branches used the new view from the start of intake. The other branches kept their existing view during intake.

**M02.** Branches with the new view saw a prompt to nominate a responsible maintenance role when submitting a ticket. If the receiving technician was already signed in to the queue, the ticket card displayed a named acceptance button beside the nomination. The action wrote that technician’s identifier and the time to the same audit fields used by the ordinary queue. In the usual view, a technician could record the same acceptance through a status menu. Dispatcher routing and the work-order categories were unchanged across the workflows.

### 3.2 Intake and outcome definition

**M03.** The intake window ran from 3 April through 28 May 2023, inclusive, for eight calendar weeks. The common administrative cutoff for acceptance records was 4 June 2023 at 23:59 local time. An eligible ticket was a new, non-urgent building fault submitted during intake by an analyzed branch. Emergency requests, IT faults and entries marked as duplicates on the day of submission were outside the intake definition. The unit of the interval comparison was the eligible ticket with two usable timestamps.

**M04.** The start was the timestamp of submission to the shared queue. The endpoint was the first audit-log acceptance carrying a named worker’s identifier by the common cutoff. A role nomination alone did not qualify. When a dispatcher reassigned a ticket after a named acceptance, the interval still ended at the first named acceptance. Time from submission to the physical repair, or even to a closed work order, was outside the outcome definition.

### 3.3 Audit and comparison

**M05.** A district analyst checked the queue export against the identity register before the elapsed intervals were calculated. System tests and duplicate event rows were removed from the export. Ticket histories were read in timestamp order so that later changes in the displayed owner could not replace the first acceptance. The same rule was applied to closed tickets and to tickets still open on the cutoff date. Dates were interpreted in the time zone already used by the dispatch desk. The export listed the event type and account identifier on each row. The analyst worked from the event history rather than the summary view, which showed the latest status and could omit the earlier transitions needed to reconstruct a handoff.

**M06.** We calculated medians and interquartile intervals separately by workflow using only tickets with both timestamps. We did not substitute the administrative cutoff for a missing acceptance time. The denominator for ticket intake remained all eligible tickets from included branches, so an extract could be checked independently of the interval comparison. This approach was chosen for an initial audit of what the queue could return consistently under routine operation.

## 4. Limits stated by the study team

**L01.** All participating branches belonged to one district and used the same maintenance software and centralized dispatch service. The participating branches were small enough for one coordinator to cover most queue queries. The results may transfer poorly to larger libraries with on-site technicians or a different dispatch arrangement. We would retain the published workflow descriptions when comparing this pilot with another service.

**L02.** Availability for the training session determined which branches used the prompt. Coordinator availability could have differed with local staffing or established queue habits. We cannot isolate the effect of the prompt from those branch differences in this comparison. Interpretations about influence on an individual branch require a design in which these factors can be separated.

## 5. What the pilot changed in the service review

**D01.** The district steering group used the pilot to distinguish assignment to a maintenance role from acceptance by a named worker. The change matters at the point when a branch decides whom to contact about a fault. In the usual workflow, a fault could be assigned to the correct role and remain in the shared queue until a person accepted it. A prompt that changed the timing of named acceptance could be useful even in a setting where the time needed to carry out repairs stayed constant.

**D02.** The recorded difference supports considering the handoff as a separate process measure in future service reviews. It does not identify how much earlier the worker first saw the ticket, since opening a ticket and accepting it are distinct actions. For the next service review we proposed linking handoff records to a separate log of contractor arrivals and asking branches to maintain a dated record of repeat faults. Those measures were outside this pilot.

**D03.** The immediate service decision was to preserve the named-acceptance event during a planned change to the branch dashboard. Staffing and assignment rules were left with the district dispatch service. Before applying the result to a wider rollout, the steering group would need to include branches with different support arrangements and check whether the same outcome can be observed from their routine logs. Some branches use a contractor help desk during evenings, for instance. A record from that desk would need to identify who received responsibility and when. The group could then apply the same definition of acceptance across branches, even if the screens used to enter it differed.

## References

[1] North District Library Service (2021). *Morning desk coverage and acknowledgement of facilities requests*. Internal operations review ND-21-07.
