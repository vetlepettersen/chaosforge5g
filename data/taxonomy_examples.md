# Fault taxonomy (from the master's pre-project)

- R - Compute and resource: an NF does not get the resources it needs
  (pod crash, CPU or memory pressure, noisy neighbour). Usually Chaos Mesh
  PodChaos / StressChaos.
- N - Network: the connection between components is degraded or broken
  (delay, loss, partition, bandwidth limit). Usually Chaos Mesh NetworkChaos.
- C - Configuration and lifecycle: a wrong configuration or a broken operation by
  a person or an automated process (bad rolling update, wrong network policy,
  wrong PLMN/DNN/TAC, wrong replicas or limits). Usually a Kubernetes manifest or
  `kubectl patch` on a Deployment, ConfigMap or NetworkPolicy.
- S - CNF-internal state: the NF keeps running but has lost or corrupted its
  knowledge of users and sessions (AMF forgets UEs, SMF and UPF disagree on
  sessions, stale NRF registry). Usually NOT expressible with Chaos Mesh or
  kubectl: answer with mechanism "custom" and describe what tool would be needed.

# One worked example per class (labels below are illustrative: in your answer use
# the exact labels and names from the NF catalogue)

## R example
{"mechanism": "chaos-mesh", "target_nf": "amf", "fault_class": "R",
 "artifact": "apiVersion: chaos-mesh.org/v1alpha1\nkind: PodChaos\nmetadata:\n  name: r-amf-pod-failure\n  namespace: open5gs\nspec:\n  action: pod-failure\n  mode: one\n  duration: \"60s\"\n  selector:\n    namespaces: [open5gs]\n    labelSelectors:\n      app.kubernetes.io/name: amf\n",
 "expected_5g_impact": "New UE registrations fail while the AMF is unavailable; existing PDU sessions on the UPF may continue.",
 "rollback": "Delete the PodChaos resource or wait for the duration to end."}

## N example
{"mechanism": "chaos-mesh", "target_nf": "smf", "fault_class": "N",
 "artifact": "apiVersion: chaos-mesh.org/v1alpha1\nkind: NetworkChaos\nmetadata:\n  name: n-smf-upf-delay\n  namespace: open5gs\nspec:\n  action: delay\n  mode: all\n  selector:\n    namespaces: [open5gs]\n    labelSelectors:\n      app.kubernetes.io/name: smf\n  direction: to\n  target:\n    mode: all\n    selector:\n      namespaces: [open5gs]\n      labelSelectors:\n        app.kubernetes.io/name: upf\n  delay:\n    latency: \"200ms\"\n    jitter: \"20ms\"\n  duration: \"120s\"\n",
 "expected_5g_impact": "PDU session establishment time increases because N4 (PFCP) messages are delayed.",
 "rollback": "Delete the NetworkChaos resource."}

## C example
{"mechanism": "kubectl-patch", "target_nf": "nrf", "fault_class": "C",
 "artifact": {"resource": "deployment", "name": "open5gs-nrf", "patch_type": "merge",
              "patch": "{\"spec\": {\"replicas\": 0}}"},
 "expected_5g_impact": "NFs cannot discover each other; new registrations and session setups fail.",
 "rollback": "Patch replicas back to 1."}

## S example
{"mechanism": "custom", "target_nf": "smf", "fault_class": "S",
 "artifact": "Needs a custom tool: delete one PFCP session on the UPF only (e.g. through the UPF's management interface or a debug API), so the SMF still believes the session exists. Chaos Mesh and kubectl cannot change this state.",
 "expected_5g_impact": "The UE's data traffic stops while the control plane reports the session as active (a silent failure).",
 "rollback": "Re-establish the PDU session or restart the UE."}
