# Pre-Order PCBA Review Checklist

A **closed** 7-section checklist for reviewing a PCB/PCBA before submitting fabrication and assembly files. It replaces open-ended "find bugs" prompting — which never terminates — with a finite set of engineering gates walked to completion. A board is "reviewed" when every item below has been explicitly verified or marked N/A with a concrete reason.

## Ground Rules

- **Sequence of authority:** Product requirements drive the schematic and PCB; firmware is iterated against physical hardware once the board exists.
- **Docs are derived *from* the board:** BOM tables, wiring schedules, and pinout notes record what the copper actually implements. When a doc disagrees with copper, fix the doc unless copper violates a requirement.
- **Do not churn a verified board for cosmetic tweaks:** On dense boards, moving copper introduces marginal risk of new collisions or clearance regressions. Weigh every late edit against re-verification cost.
- **Verify against as-built Gerbers:** Run `gerber-check` on the exact `.gerbers.zip` sent to the fab house, with the fab's own minimums and the board's netlist, rather than trusting only the EDA tool's internal DRC.

---

## 1. Electrical Correctness & Pinout

- [ ] **Net connectivity** — every pin connects to its intended net; `gerber-check --netlist <board>.circuit.json` reports `0` shorts and `0` opens against the as-built copper. Without a netlist the tool does not check connectivity: verify it another way and record how.
- [ ] **Power rail topology** — each IC and peripheral receives its rated voltage; regulators are sized for worst-case simultaneous load with margin; no unlevel-shifted rail feeds an intolerant input.
- [ ] **Pull-ups / pull-downs** — every input requiring a defined idle or boot state has a pull resistor (reset, enable, chip-select, open-drain buses like I²C, UART RX idle, unused logic inputs).
- [ ] **Decoupling & bulk capacitance** — local bypass capacitor placed close to every power pin; bulk reservoir capacitance sized near high-di/dt loads and regulator inputs/outputs.
- [ ] **Analog & reference integrity** — ADC references, sensor dividers, and high-impedance nodes isolated from noisy switching currents and high-voltage rails.
- [ ] **Reset & boot straps** — MCU/SoC boot-strapping pins cannot be pulled into the wrong boot mode by attached peripherals at power-up.
- [ ] **Unused pins** — explicitly tied or left open according to each component datasheet (never left indeterminate).

## 2. Current, Power & Thermal

- [ ] **Trace & pour ampacity** — power traces, pours, and via arrays sized per IPC-2152 / IPC-2221 for continuous current at acceptable temperature rise.
- [ ] **Copper-weight alignment** — ampacity and impedance calculations match the exact fab copper weight being ordered (e.g., 1 oz vs 2 oz outer/inner).
- [ ] **Connector & terminal ratings** — headers, screw terminals, and board-to-wire connectors rated above peak continuous current with derating.
- [ ] **Component power dissipation** — linear regulators, buck converters, drivers, and MOSFETs checked for worst-case junction temperature, thermal pads, copper heatsinking pours, and thermal vias.
- [ ] **Inrush & transient currents** — startup surge into bulk capacitors, motors, solenoids, or heaters does not trip supply OCP or exceed switch SOA.
- [ ] **Voltage drop** — resistive drop across long or narrow power paths keeps remote loads well inside supply tolerance.

## 3. Protection & Safety

- [ ] **Reverse-polarity protection** — power inputs guarded against reversed supply connections (or mechanically keyed with documented rationale).
- [ ] **Overvoltage & surge suppression** — TVS diodes or clamping sized above max normal rail and below downstream absolute maximum ratings.
- [ ] **ESD protection on external I/O** — lines leaving the enclosure (USB, UART, buttons, external sensors) protected with low-capacitance ESD diodes near the connector.
- [ ] **Overcurrent & fusing** — fuse, PTC, eFuse, or explicitly verified upstream current-limited supply bounds fault current safely.
- [ ] **Inductive kickback** — flyback/freewheeling diodes or snubbers on every relay, solenoid, motor, valve, and buzzer coil.
- [ ] **Fail-safe behavior** — outputs default to a safe physical state during MCU reset, brown-out, firmware hang, or unplugged sensor.
- [ ] **Back-EMF & mixed-voltage isolation** — motor/actuator rails cannot back-power logic rails or trigger CMOS latch-up across unpowered domains.

## 4. Signal Integrity & EMC

- [ ] **Reference plane continuity** — solid ground/reference return plane beneath high-speed and sensitive traces; no fast signals crossing plane splits.
- [ ] **Return-current loops** — switching loops (buck converters, gate drives, motor H-bridges) kept compact to minimize radiated loop area.
- [ ] **Crosstalk & isolation** — high-dv/dt or high-current switching copper spaced away from sensitive analog, clock, or communication nets.
- [ ] **Off-board I/O filtering** — series damping resistors, RC filters, or ferrite beads placed at connector entry where needed.
- [ ] **Clock & crystal layout** — crystal and load caps kept short, symmetric, grounded cleanly, and away from noisy switching traces.
- [ ] **Emissions & regulatory scope** — pre-compliance/EMC constraints addressed if certification applies, or explicitly marked N/A.

## 5. DFM & Assembly

- [ ] **Copper-to-copper clearances** — independent `gerber-check` confirms every copper layer meets the fab's published minimum, passed as `--min-clearance-mm`.
- [ ] **Trace width & via geometry** — minimum trace width (not measured by `gerber-check`), drill diameter, and via and component-hole annular rings within the fab's standard tier, passed as `--min-drill-mm`, `--min-via-annular-mm`, and `--min-pth-annular-mm`.
- [ ] **NPTH & board-edge pullback** — non-plated holes and the routed board outline clear copper pours and traces by the fab's minimums, passed as `--min-npth-mm` and `--min-edge-mm`.
- [ ] **Solder mask & silkscreen** — no solder-mask slivers bridging fine-pitch pads; no silkscreen ink overlapping exposed copper pads; legible refdes and polarity marks.
- [ ] **Single- vs. double-sided assembly** — assembly side placement matches cost/fixture constraints; component courtyards and heights clear pick-and-place nozzles and neighboring tall parts.
- [ ] **Fiducials & tooling** — global optical fiducials (and local fiducials near fine-pitch QFN/BGA parts) present with clean solder-mask keepout.
- [ ] **Paste / stencil coverage** — independent `gerber-check` confirms every paste aperture lands on copper and, with `--netlist`, that every SMD component pad carries paste; aperture size and reduction are checked by eye.

## 6. Sourcing & Footprint Fidelity

- [ ] **Every assembled part sourced** — exact manufacturer/distributor part number assigned in BOM with verified stock and non-EOL lifecycle (second sources noted for critical parts).
- [ ] **Assembly tier & feeder fees** — the assembler's per-part surcharges (at JLCPCB, Basic vs. Extended) and consigned-part costs reviewed before checkout.
- [ ] **Footprint verified against the real datasheet/import** — pad pitch, pad size, thermal pad, pin numbering, body outline, and 3D height verified directly against the exact ordered part's datasheet or verified EDA import — never assumed from a generic library footprint.
- [ ] **Polarity & pin-1 orientation** — pick-and-place rotation (`CPL` / centroid CSV) verified against fab house zero-rotation conventions for diodes, electrolytics, LEDs, connectors, and ICs.
- [ ] **Component stress derating** — capacitor voltage ratings (especially MLCC DC-bias derating), resistor power ratings, and temperature grades have clear margin above operating stress.

## 7. Board-Driven Documentation

- [ ] **BOM synchronized** — checked-in BOM markdown/CSV matches the exact fab bundle parts, quantities, and refdes.
- [ ] **Wiring & harness schedules synchronized** — connector pinouts, wire gauges, and mating plugs match the board's copper and keying.
- [ ] **Pinout & interface tables synchronized** — GPIO maps, bus addresses, and test-point lists reflect actual copper (recorded from the board).
- [ ] **Dated review snapshot** — sign-off notes record the exact Gerber bundle/commit reviewed without stale narrative drift.

---

## Sign-Off

Static verification proves known defect classes absent; past checklist completion, the highest-value next step is building and testing physical hardware (thermal reality, real EMI/noise, mechanical fit, and fault injection).
