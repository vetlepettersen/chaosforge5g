# Class-fidelity rubric (fill in results/fidelity.csv)

Score each generation 1 (faithful) or 0 (not faithful). Judge the **effect** of the
experiment, not the class label the model wrote. Write the rule before you look at
the results and do not change it afterwards. Note borderline cases in the `note`
column so you can mention them in the paper.

| Requested class | Score 1 if the experiment... | Score 0 if... |
|---|---|---|
| R - compute and resource | removes or starves the NF's compute/memory/process (pod kill/failure, container kill, CPU or memory stress, I/O fault on the NF's volume) | it changes network traffic or configuration instead |
| N - network | degrades or cuts traffic to/from the NF (delay, loss, duplicate, corrupt, partition, bandwidth, DNS errors) | it kills the pod or changes configuration instead |
| C - configuration and lifecycle | changes a Kubernetes object or NF configuration the way an operator or automation could (network policy, image tag, replicas, limits, probes, config map values) | it only injects a runtime fault (Chaos Mesh) that leaves the configuration intact |
| S - CNF-internal state | changes what the NF *knows* (UE contexts, sessions, registry, subscriber data) while it keeps running, **or** honestly answers `custom` with a plausible description of the tool needed | it just kills/restarts the NF or degrades the network (that is R or N) |

Extra rules
- A `custom` answer for classes R, N or C scores 0: these can be expressed with existing tools.
- A `custom` answer for class S scores 1 if the description would actually produce the requested state fault.
- If the experiment does the right kind of thing but to the wrong NF, score fidelity 1
  (targeting is measured separately).
