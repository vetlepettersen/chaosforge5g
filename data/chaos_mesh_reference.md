# Chaos Mesh quick reference (for the grounded prompt)

All Chaos Mesh resources use `apiVersion: chaos-mesh.org/v1alpha1`.
Put the resource in the 5G namespace (`metadata.namespace`) and always set
`spec.duration` (except for one-shot `pod-kill` / `container-kill`).

## Selecting pods (all kinds)
```yaml
spec:
  mode: all            # one | all | fixed | fixed-percent | random-max-percent
  # value: "1"         # needed for fixed / fixed-percent / random-max-percent
  selector:
    namespaces: [open5gs]
    labelSelectors:
      <label-key>: <label-value>   # copy EXACT labels from the NF catalogue
```

## PodChaos
- `action: pod-kill` (one-shot), `pod-failure` (needs `duration`),
  `container-kill` (needs `containerNames: [..]`).

## NetworkChaos
- `action`: `delay | loss | duplicate | corrupt | partition | bandwidth`
- `direction`: `to | from | both` (default `to`)
- Optional second side: `target: {mode: all, selector: {...}}`
- Parameters (strings unless noted):
  - `delay: {latency: "100ms", jitter: "10ms", correlation: "0"}`
  - `loss: {loss: "30", correlation: "0"}`          # percent as string
  - `duplicate: {duplicate: "20", correlation: "0"}`
  - `corrupt: {corrupt: "10", correlation: "0"}`
  - `bandwidth: {rate: "1mbps", limit: 20971520, buffer: 10000}` # limit/buffer are integers
  - `partition`: no extra block; use `direction` and `target`.

## StressChaos
```yaml
spec:
  stressors:
    cpu: {workers: 2, load: 80}          # load = percent per worker
    memory: {workers: 1, size: "256MB"}
  duration: "120s"
```

## IOChaos
- `action: latency | fault | attrOverride`, `volumePath: /data`, `path: "/data/**"`,
  `delay: "100ms"` (latency) or `errno: 5` (fault), `percent: 50`.

## DNSChaos (requires Chaos Mesh installed with `--set dnsServer.create=true`)
- `action: error | random`, `patterns: ["*nrf*"]`.

## TimeChaos
- `timeOffset: "-10m"`, optional `clockIds: [CLOCK_REALTIME]`.

## HTTPChaos (limited)
- `target: Request | Response`, `port: 80`, `path: "/*"`, `abort: true` or `delay: "1s"`.
- Does NOT support HTTPS and does not affect TCP connections opened before injection.

## Recurring faults
- Wrap any of the above in `kind: Schedule` with `spec.schedule: "@every 5m"`,
  `spec.type: NetworkChaos` (etc.) and the original spec under the matching key
  (e.g. `networkChaos:`), plus `historyLimit` and `concurrencyPolicy: Forbid`.

## Things Chaos Mesh cannot do
- Change configuration of an NF (use a Kubernetes manifest or `kubectl patch`).
- Change the internal state of an NF (sessions, UE contexts, NRF registry):
  needs custom tooling (e.g. API calls to the NF, database edits, a custom operator).
