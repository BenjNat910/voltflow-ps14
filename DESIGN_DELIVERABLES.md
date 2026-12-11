# VoltFlow PS14 — Core Algorithms, Flowchart & UML Deliverables

This document contains the formal **Core Algorithms**, **System Flowchart**, **UML Use-Case Diagram**, **UML Class Diagram**, **UML State-Machine Diagram**, and **Sequence Diagram** for **VoltFlow PS14: EV Charging Station & Solar-BESS Microgrid Management**, aligned 1:1 with the implemented Python backend in [backend/](file:///Users/kushal/EV%20station%20management/backend).

---

## 1. Core Mathematical Equations & Algorithms

### Key Formulations
1. **Departure Slack**:
   $$\text{Slack}(v) = (t_{\text{departure}} - t_{\text{now}}) - t_{\text{required}}(v)$$
2. **Non-Linear CC-CV + Thermal Derating Duration**:
   - $P_{\text{eff}} = \min(P_{\text{alloc}}, P_{\text{bay}}, P_{\text{onboard}}) \times f_{\text{temp}}$, where $f_{\text{temp}} = 0.88$ if $T_{\text{amb}} \ge 40^\circ\text{C}$ and $P_{\text{bay}} \ge 50\text{ kW}$, $0.95$ if $T_{\text{amb}} \ge 35^\circ\text{C}$, else $1.0$.
   - $E_{\text{CC}} = \max\!\left(0, \frac{\min(80, \text{SoC}_{\text{target}}) - \text{SoC}_{\text{curr}}}{100}\right) \cdot C_{\text{batt}}$, $\quad E_{\text{CV}} = \max\!\left(0, \frac{\text{SoC}_{\text{target}} - \max(80, \text{SoC}_{\text{curr}})}{100}\right) \cdot C_{\text{batt}}$
   - $t_{\text{required}}(v) = 60 \left(\frac{E_{\text{CC}}}{P_{\text{eff}}} + \frac{E_{\text{CV}}}{0.5 \cdot P_{\text{eff}}}\right)\text{ min}$
3. **Weighted Multi-Criteria Dispatch Score**:
   $$A(v, c) = w_1 C + w_2 S + w_3 U + w_4 E + w_5 T + w_6 F + w_7 R$$
   where $C$ = compatibility/no-waste fit, $S$ = slack urgency, $U$ = emergency/priority tier, $E$ = Eco/CC-CV efficiency, $T$ = shortest duration, $F$ = starvation aging ratio ($\text{wait} / \text{threshold}$), $R$ = solar/carbon alignment.
4. **Proportional Flexible Grid Throttling** (when $P_{\text{demand}} > P_{\text{cap,eff}}$):
   - Lock $100\%$ requested power for Urgent sessions ($P_{\text{urgent}}$)
   - Remaining flexible budget: $P_{\text{rem}} = \max(0, P_{\text{cap,eff}} - P_{\text{urgent}})$
   - For each flexible session $j$:
     $$P_{\text{alloc}, j} = P_{\text{req}, j} \times \frac{P_{\text{rem}}}{\sum_{k \in \text{Flexible}} P_{\text{req}, k}}$$

---

### Algorithm 1: Smart EV Dispatch, Preemption & Grid Allocation
*(Implemented across `register_vehicle`, `dispatch_queues`, `_find_best_bay_for`, `_try_urgent_preemption`, and `allocate_grid_power`)*

```text
ALGORITHM DispatchAndAllocate(StationState, Queues Q50, Q22, Bays B[1..4], Policy P, Weights W):
  INPUT:
    Q50, Q22        // Separate 50 kW DC and 22 kW AC waiting queues
    B[1..4]         // 2x 50 kW DC bays, 2x 22 kW AC bays (idle | occupied | faulted)
    P               // Selected algorithm: FCFS | Priority | Dynamic_SJF | EDF_FC | Weighted_Score
    P_cap_eff       // Utility grid cap (100 kW or 65 kW brownout) + Solar EV offset + BESS boost
    T_wait_thresh   // Starvation threshold (default 45 min)

  STEP 1: Starvation & Aging Check
    FOR each session s in (Q50 U Q22):
      Recompute t_required(s) using CC-CV + thermal factor
      Slack(s) <- (t_departure(s) - t_now) - t_required(s)
      IF wait_time(s) >= T_wait_thresh THEN
        s.aging_boost_applied <- TRUE
        Apply fairness boost (+0.30 to A(v,c) / aging rank promotion)
      END IF
    END FOR

  STEP 2: Policy Ranking
    Compute A(v,c) = w1*C + w2*S + w3*U + w4*E + w5*T + w6*F + w7*R for every queued s
    Sort Q50 and Q22 according to selected SchedulingPolicy P

  STEP 3: Bay Allocation Loop (No-Waste, Overflow & Urgent Preemption)
    REPEAT
      dispatched <- FALSE
      Merge Q50 U Q22 into priority-sorted candidates list
      FOR each candidate s in candidates:
        // Rule #13: 11 kW No-Waste Bay Guard
        IF s.onboard_max_kw <= 11.0 AND exists idle healthy 22 kW bay b22 THEN
          bay <- b22; s.no_waste_guard_applied <- TRUE
        // Direct 50 kW DC Match
        ELSE IF s.preferred_bay_type == "50kW_DC" AND exists idle healthy 50 kW bay b50 THEN
          bay <- b50
        // Direct 22 kW AC Match
        ELSE IF s.preferred_bay_type == "22kW_AC" AND exists idle healthy 22 kW bay b22 THEN
          bay <- b22
        // Rule #8: 22 kW -> 50 kW Overflow Transfer
        ELSE IF s.preferred_bay_type == "22kW_AC" AND len(Q50) == 0
                AND (len(Q22) >= overflow_thresh OR s.wait_time >= 0.5 * T_wait_thresh)
                AND exists idle healthy 50 kW bay b50 THEN
          bay <- b50; s.overflow_22_to_50 <- TRUE  // power capped at s.onboard_max_kw
        // Rule #14: Urgent EDF-FC Preemption
        ELSE IF bay is NULL AND s.is_urgent(t_now) THEN
          Search compatible occupied bays for Flexible incumbent inc where:
            inc.soc >= 70.0% AND inc.slack >= 180.0 min AND NOT inc.is_urgent_tier
          IF found THEN
            Select incumbent with max(soc, slack)
            Pause inc back to front of its lane queue (status <- "preempted")
            bay <- inc.bay; s.preempted_other_session <- TRUE
          END IF
        END IF

        IF bay != NULL THEN
          Remove s from its queue; assign s to bay; dispatched <- TRUE; BREAK
        END IF
      END FOR
    UNTIL NOT dispatched

  STEP 4: Grid Cap & Proportional Flexible Throttling (Req #15 & #16)
    P_demand <- SUM(s.requested_kw for active s in B)
    IF P_demand <= P_cap_eff THEN
      FOR each active s: s.allocated_kw <- s.requested_kw
    ELSE
      Urgent <- {active s | s.is_urgent}
      Flexible <- {active s} \ Urgent
      Lock 100% requested_kw for Urgent (or scale proportionally only if SUM(Urgent) > P_cap_eff)
      P_rem <- MAX(0, P_cap_eff - SUM(s.allocated_kw for s in Urgent))
      ratio <- MIN(1.0, P_rem / MAX(1e-6, SUM(f.requested_kw for f in Flexible)))
      FOR each f in Flexible:
        f.allocated_kw <- f.requested_kw * ratio
      END FOR
    END IF
END ALGORITHM
```

---

### Algorithm 2: Solar-BESS Microgrid Controller & Continuous Learning
*(Implemented in `update_environment_and_microgrid`, `step_simulation`, and `ContinuousLearningMLSystem`)*

```text
ALGORITHM MicrogridAndContinuousLearning(t_now, raw_demand, base_cap, solar_kw, bess_soc):
  1. Query WarmStartRandomForest.predict_proba(9 microgrid features) -> shortage_prob, bess_probs
  2. net_deficit <- raw_demand - base_cap - solar_kw
  3. IF net_deficit > 0.1 OR (shortage_advice == "discharge_boost" AND solar_kw < 2.0):
       bess_kw <- -MIN(25.0, MAX(net_deficit, 15.0 if surge_active else 0))   // Boost up to +25 kW
     ELSE IF solar_kw >= 0.5 AND bess_soc < 49.95 AND net_deficit < -0.2:
       solar_needed_for_cap <- MAX(0, raw_demand - base_cap)
       bess_kw <- +MIN(25.0, MAX(0, solar_kw - solar_needed_for_cap))       // Auto-charge BESS from PV
     ELSE:
       bess_kw <- 0.0
  4. Update bess_soc <- clamp(bess_soc + bess_kw * dt_hours, 0, 50.0)
  5. effective_cap <- MIN(130.0, base_cap + MAX(0, solar_kw - MAX(0, bess_kw)) + MAX(0, -bess_kw))
  6. On every completed session:
       - Emit Driver Receipt with Carbon Saved (kg CO2) badge
       - Append session row to data/session_history.csv
       - Push interval observation to live_buffer; when len(live_buffer) >= 5,
         call WarmStartRandomForest.fit_batch() to add incremental trees & persist artifact
```

---

## 2. Core Operation Flowchart (Dispatch, Preemption & Power Allocation)

```mermaid
flowchart TD
    A(["Vehicle Arrives / Simulation Step"]) --> B{"Validate Inputs: SoC 0..100, Target >= Current, Connector, Unique Plate"}
    B -- Invalid --> ERR["Raise Custom Exception & Show Error"]
    B -- Valid --> C{"Eco-Saver Requested?"}

    C -- Yes --> D{"Peak Surge Active?"}
    D -- Yes --> E["Reject Eco-Saver, Apply 1.2x Surge Tariff"]
    D -- No --> F["Grant Eco-Saver: Cap 80% SoC & Min Rate"]

    C -- No --> G{"Target > 80% SoC?"}
    G -- Yes --> H["Prompt User: Stop at 80% vs Keep 100% CV Taper"]
    G -- No --> I["Keep Requested Target SoC"]

    E --> J["Persist Vehicle JSON & Enqueue in 50kW or 22kW Queue"]
    F --> J
    H --> J
    I --> J

    J --> K["Compute CC-CV Duration, Slack(v), Aging Flag & Score A(v,c)"]
    K --> L{"11 kW Onboard & 22 kW Bay Free?"}
    L -- Yes --> M["No-Waste Guard: Assign 22 kW AC Bay"]
    L -- No --> N{"Primary Compatible Bay Free?"}
    N -- Yes --> O["Assign Primary 50 kW DC or 22 kW AC Bay"]
    N -- No --> P{"50 kW Queue Empty & 22 kW Queue High & 50 kW Bay Free?"}
    P -- Yes --> Q["Overflow Transfer to 50 kW Bay Capped at Onboard kW"]
    P -- No --> R{"Urgent Arrival & Flexible Incumbent SoC>=70% & Slack>=180m?"}
    R -- Yes --> S["Preempt Incumbent to Queue & Assign Freed Bay"]
    R -- No --> T["Retain in Queue & Update Blended Queue ETA"]

    M --> U["Compute Microgrid Solar + BESS Boost & Effective Cap"]
    O --> U
    Q --> U
    S --> U
    T --> U

    U --> V{"Total Demand <= Effective Cap?"}
    V -- Yes --> W["Deliver 100% Requested Power to All Active Bays"]
    V -- No --> X["Lock 100% Urgent Power & Throttle Flexible Proportionally"]
    W --> Y["Step Charge Progress, Cost, Carbon Saved & Continuous ML Retrain"]
    X --> Y
```

---

## 3. UML Use-Case Diagram

```mermaid
flowchart LR
    subgraph Actors_Left["Primary Human Actors"]
        DRV["EV Driver / Fleet User"]
        OFF["Station Operations Officer"]
    end

    subgraph System["VoltFlow PS14 EV Charging Station Management System"]
        UC1(["UC1: Register EV & Validate Specs / Connector"])
        UC2(["UC2: Prompt 80% Peak Cap & Eco-Saver Toggle"])
        UC3(["UC3: View Live Queue Position, Next-Bay ETA & Slack(v)"])
        UC4(["UC4: Configure Policy, Traffic Mode & Weights A(v,c)"])
        UC5(["UC5: Smart Dual-Queue Dispatch, Overflow & Urgent Preemption"])
        UC6(["UC6: Enforce Grid Cap & Proportional Flexible Throttling"])
        UC7(["UC7: Trigger Chaos Simulator (Fault, 65 kW Brownout, Emergency)"])
        UC8(["UC8: Generate Itemized Receipt & Carbon Saved Badge"])
        UC9(["UC9: Automate Solar-BESS Dispatch & Continuous ML Retrain"])
    end

    subgraph Actors_Right["External Systems"]
        GRID["Utility Grid & Solar-BESS Microgrid"]
        ML["Continuous Learning ML Pipeline & Datasets"]
        BAY["4 Charger Bays (2x 50kW DC, 2x 22kW AC)"]
    end

    DRV --> UC1
    DRV --> UC2
    DRV --> UC3
    DRV --> UC8

    OFF --> UC4
    OFF --> UC5
    OFF --> UC7
    OFF --> UC9

    UC1 -.->|include| UC2
    UC5 -.->|extend| UC6
    UC7 -.->|include| UC5
    UC7 -.->|include| UC6

    UC5 --> BAY
    UC6 --> GRID
    UC9 --> GRID
    UC9 --> ML
    UC3 --> ML
```

---

## 4. UML Class Diagram

```mermaid
classDiagram
    class Vehicle {
        <<abstract>>
        +str company
        +str make
        +str registration_number
        +float battery_capacity_kwh
        +float onboard_max_kw
        +float current_soc_pct
        +float target_soc_pct
        +str connector
        +str priority_tier
        +preferred_bay_type()* str
        +priority_weight()* float
        +is_eligible_for_22kw_lane()* bool
        +energy_required_kwh() float
        +to_json() str
    }

    class ElectricCar {
        +preferred_bay_type() str
        +priority_weight() float
    }
    class ElectricBike {
        +preferred_bay_type() str
        +priority_weight() float
    }
    class ElectricAuto {
        +preferred_bay_type() str
        +priority_weight() float
    }
    class EmergencyVehicle {
        +preferred_bay_type() str
        +priority_weight() float
    }

    Vehicle <|-- ElectricCar
    Vehicle <|-- ElectricBike
    Vehicle <|-- ElectricAuto
    Vehicle <|-- EmergencyVehicle

    class ChargingBay {
        <<abstract>>
        +str bay_id
        +str lane_type
        +float max_power_kw
        +set supported_connectors
        +str status
        +ChargingSession active_session
        +can_accept(vehicle, allow_overflow)* bool
        +effective_power_kw(alloc_kw, temp_c) float
        +assign(session) void
        +release() ChargingSession
    }

    class DCFastBay50kW {
        +can_accept(vehicle, allow_overflow) bool
    }
    class ACStandardBay22kW {
        +can_accept(vehicle, allow_overflow) bool
    }

    ChargingBay <|-- DCFastBay50kW
    ChargingBay <|-- ACStandardBay22kW

    class ChargingSession {
        +str session_id
        +Vehicle vehicle
        +str status
        +float requested_power_kw
        +float allocated_power_kw
        +float energy_delivered_kwh
        +float total_cost_inr
        +float slack_min
        +float weighted_score_a_vc
        +float carbon_saved_kg
        +refresh_estimates(now, temp, bay_kw) void
        +is_flexible_preemptable(now) bool
        +to_receipt(carbon_gco2) dict
    }

    class SchedulingPolicy {
        <<abstract>>
        +str name
        +rank_key(session, bay, weights)* tuple
    }
    class FCFSPolicy
    class PriorityPolicy
    class DynamicSJFPolicy
    class EDFFCPolicy
    class WeightedScorePolicy

    SchedulingPolicy <|-- FCFSPolicy
    SchedulingPolicy <|-- PriorityPolicy
    SchedulingPolicy <|-- DynamicSJFPolicy
    SchedulingPolicy <|-- EDFFCPolicy
    SchedulingPolicy <|-- WeightedScorePolicy

    class WarmStartRandomForest {
        +str name
        +str task
        +list trees
        +fit_batch(X, y, n_new_trees, batch_id) dict
        +predict_proba(row) list
        +predict(row) float
    }

    class ContinuousLearningMLSystem {
        +WarmStartRandomForest shortage_forest
        +WarmStartRandomForest bess_enable_forest
        +WarmStartRandomForest queue_eta_forest
        +WarmStartRandomForest policy_forest
        +train_all_datasets() dict
        +predict_microgrid_bess_decision(...) dict
        +record_live_observation(...) dict
    }

    class StationManager {
        +list bays
        +list queue_50kw
        +list queue_22kw
        +set active_reg_numbers
        +WeightConfig weights
        +ContinuousLearningMLSystem ml
        +register_vehicle(payload) dict
        +dispatch_queues() void
        +step_simulation(dt_minutes) dict
        +toggle_bay_fault(bay_id) dict
        +toggle_brownout(force_1830) dict
        +inject_walkin_emergency() dict
    }

    StationManager "1" *-- "4" ChargingBay : manages
    StationManager "1" *-- "0..*" ChargingSession : schedules
    StationManager "1" --> "1" SchedulingPolicy : uses
    StationManager "1" *-- "1" ContinuousLearningMLSystem : embeds
    ContinuousLearningMLSystem "1" *-- "4" WarmStartRandomForest : orchestrates
    ChargingBay "1" o-- "0..1" ChargingSession : serves
    ChargingSession "1" *-- "1" Vehicle : wraps
```

---

## 5. UML State-Machine Diagram (Charging Session Lifecycle)

```mermaid
stateDiagram-v2
    [*] --> Validated : "Submit EV Registration"
    Validated --> Rejected : "Invalid SoC / Duplicate Plate / Bad Connector"
    Rejected --> [*]

    Validated --> Queued_50kW : "Car / Emergency (>11 kW)"
    Validated --> Queued_22kW : "Bike / Auto / <=11 kW Guard"

    Queued_22kW --> Charging_CC : "22 kW Bay Free or 22->50 Overflow"
    Queued_50kW --> Charging_CC : "50 kW Bay Free or Urgent Preemption"

    Charging_CC --> Charging_CV : "SoC Crosses 80% (50% Taper Speed)"
    Charging_CC --> Preempted : "Rule #14 Urgent Arrival (SoC>=70%, Slack>=180m)"
    Charging_CV --> Preempted : "Rule #14 Urgent Arrival (Slack>=180m)"
    Preempted --> Queued_50kW : "Re-insert Front of Queue"
    Preempted --> Queued_22kW : "Re-insert Front of Queue"

    Charging_CC --> Fault_Requeued : "Chaos 1: Charger Bay Faulted"
    Charging_CV --> Fault_Requeued : "Chaos 1: Charger Bay Faulted"
    Fault_Requeued --> Queued_50kW : "Auto-Redistribute"
    Fault_Requeued --> Queued_22kW : "Auto-Redistribute"

    Charging_CC --> Completed : "Target SoC = 80% (Eco / Peak Cap)"
    Charging_CV --> Completed : "Target SoC Reached (up to 100%)"
    Completed --> [*] : "Emit Receipt + Append CSV + ML Batch Check"
```

---

## 6. UML Sequence Diagram (Arrival → Microgrid Dispatch → Receipt & ML Retrain)

```mermaid
sequenceDiagram
    actor User as "EV Driver / Officer"
    participant UI as "VoltFlow Frontend"
    participant API as "HTTP Server"
    participant SM as "StationManager"
    participant SCH as "Scheduler & Physics"
    participant ML as "ContinuousLearningML"

    User->>UI: "Register EV (Target 100%)"
    UI-->>User: "Prompt: Stop at 80% vs CV Taper?"
    User->>UI: "Confirm Choice"
    UI->>API: "POST /api/vehicles/register"
    API->>SM: "register_vehicle(payload)"
    SM->>SM: "create_vehicle() & persist data/vehicles/{REG}.json"
    SM->>SCH: "dispatch_queues() + allocate_grid_power()"
    SM->>ML: "predict_microgrid_bess_decision()"
    ML-->>SM: "charge_solar or discharge_boost (+25 kW)"
    API-->>UI: "201 Created + Updated Station State"

    loop "Every Simulation Step (Play / +5m / +15m)"
        UI->>API: "POST /api/simulation/step"
        API->>SM: "step_simulation(dt)"
        SM->>SCH: "advance_soc_step() (CC-CV + Thermal Derate)"
        alt "Session Hits Target SoC"
            SM->>SM: "Generate Receipt (Carbon Saved kg CO2)"
            SM->>SM: "Append row to data/session_history.csv"
            SM->>ML: "record_live_observation() -> WarmStart fit_batch()"
        end
        SM-->>API: "Updated Bays, Queues, Telemetry & Receipts"
        API-->>UI: "200 OK JSON"
    end
```
