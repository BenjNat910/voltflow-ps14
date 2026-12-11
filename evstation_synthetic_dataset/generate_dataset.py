#!/usr/bin/env python3
"""Generate linked synthetic EV station management training data. Seeded; no real people/data."""
import csv, json, random, math, os
from datetime import datetime, timedelta, timezone
from pathlib import Path

SEED=140714
R=random.Random(SEED)
OUT=Path(__file__).resolve().parent
N_SESSIONS=10000
N_SCENARIOS=12000
UTC=datetime(2026,1,1,tzinfo=timezone.utc)
VEH_TYPES={
 'car': {'prefix':'EVcar','battery':(30,110),'onboard':(7,22),'connectors':['CCS2','Type2']},
 'bike': {'prefix':'EVbike','battery':(2,12),'onboard':(1,7.4),'connectors':['Type2','Bharat-AC001']},
 'rikshaw': {'prefix':'EVrikshaw','battery':(4,18),'onboard':(2,11),'connectors':['Type2','Bharat-AC001']},
}
VEHICLE_MODELS={
 'car':['Tata Nexon EV','Tata Tiago EV','Tata Punch EV','MG ZS EV','Mahindra XUV400','Hyundai Kona Electric','BYD Atto 3','Citroen eC3','Tesla Model Y'],
 'bike':['Ather 450X','TVS iQube','Bajaj Chetak','Ola S1 Pro','Hero Vida V1','Ampere Nexus','River Indie','Simple One'],
 'rikshaw':['Mahindra Treo','Piaggio Ape E-City','Bajaj RE E-Tec','Euler HiLoad EV','YC Electric Yatri','Kinetic Safar Smart','Atul Elite Cargo','Lohia Narain DX'],
}

def wr_csv(name, rows):
    rows=list(rows)
    with (OUT/name).open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)

def clamp(x,a,b): return max(a,min(b,x))
def roundn(x,n=2): return round(float(x),n)
def iso(dt): return dt.isoformat().replace('+00:00','Z')

# Reference fleet
vehicles=[]
for i in range(1,501):
    typ=R.choices(list(VEH_TYPES),[.58,.20,.22])[0]; cfg=VEH_TYPES[typ]
    cap=roundn(R.uniform(*cfg['battery']),1)
    onboard=roundn(R.choice([1,2.3,3.3,7.2,7.4,11,22]) if typ=='car' else R.uniform(*cfg['onboard']),1)
    state=R.choice(['AP','MH','KA','TN','TS','DL','GJ','UP','KL','RJ'])
    district=f'{R.randint(1,99):02d}'; series=''.join(R.choice('ABCDEFGHJKLMNPRSTUVWXYZ') for _ in range(2))
    reg=f'{state}{district}{series}{i:04d}'
    vehicles.append({'vehicle_id':f"{cfg['prefix']}{i:04d}",'vehicle_type':typ,'vehicle_name':R.choice(VEHICLE_MODELS[typ]),'registration_number':reg,'battery_capacity_kwh':cap,'onboard_max_kw':onboard,'connector':R.choice(cfg['connectors']),'registered':True})
# input-focused anomalies include invalid values in dedicated test records, not master registry

sessions=[]
for i in range(1,N_SESSIONS+1):
    v=R.choice(vehicles); typ=v['vehicle_type']; cap=v['battery_capacity_kwh']
    current=roundn(R.uniform(3,96),1); peak=R.random()<.36; eco=R.random()<.22
    urgent=R.random()<.13; priority=R.choice(['ambulance','police']) if urgent and R.random()<.25 else ('urgent' if urgent else 'standard')
    target=R.choice([80,85,90,100]) if not (peak and R.random()<.65) else 80
    target=max(current+1,target) if current<99 else 100
    target=min(100,target)
    req=cap*(target-current)/100
    connector_ok=R.random()>.035
    maxpoint=22 if typ in ('bike','rikshaw') else 50
    p=min(maxpoint,v['onboard_max_kw'])
    # Heat derating, CV taper above 80%; a two-stage energy model
    cv_energy=cap*max(0,target-max(current,80))/100
    cc_energy=cap*max(0,min(target,80)-current)/100
    temp=roundn(R.uniform(18,47),1); heat=0.88 if temp>=40 else (0.95 if temp>=35 else 1.0)
    if eco: p=min(p, max(1,cap*0.1))
    effective=min(p,50 if typ=='car' else 22)*heat
    cc_h=cc_energy/max(effective,.1); cv_h=cv_energy/max(effective*.5,.1)
    duration=(cc_h+cv_h)*60
    slack=R.choice([roundn(R.uniform(-30,600),1),None])
    if slack is None: slack=roundn(R.uniform(-30,600),1)
    wait=roundn(R.triangular(0,100,15),1)
    bay='50kw' if typ=='car' else '22kw'
    cross=bay=='22kw' and R.random()<.12
    if cross: bay='50kw'
    scenario=R.choice(['normal','rush','high_power_arrivals','sudden_burst','low_station_power','fault','brownout','solar_surplus'])
    tariff=R.choice([8.0,10.0,12.0]); hour=R.randrange(24)
    peak_tariff=hour in range(16,22); solar=roundn(R.uniform(0,30) if 9<=hour<=16 else R.uniform(0,3),1)
    bess=roundn(R.uniform(0,50),1); emissions=roundn(max(.15, .72-.018*solar),3)
    price_factor=0.8 if 9<=hour<16 else (1.2 if peak_tariff else 1.0)
    delivered=min(req,cap*max(0,target-current)/100)
    energy_price=tariff*price_factor
    cost=roundn(delivered*energy_price,2)
    sessions.append({'session_id':f'S{i:06d}','vehicle_id':v['vehicle_id'],'vehicle_type':typ,'vehicle_name':v['vehicle_name'],'registration_number':v['registration_number'],'battery_capacity_kwh':cap,'current_soc_pct':current,'target_soc_pct':target,'requested_energy_kwh':roundn(req),'onboard_max_kw':v['onboard_max_kw'],'bay_type':bay,'cross_bay_transfer':cross,'priority_class':priority,'is_urgent':urgent,'eco_mode':eco,'arrival_time':iso(UTC+timedelta(minutes=R.randint(0,525600))),'hour_local':hour,'traffic_mode':scenario,'wait_before_service_min':wait,'departure_slack_min':slack,'ambient_temp_c':temp,'peak_tariff_period':peak_tariff,'tariff_base_inr_per_kwh':tariff,'tariff_factor':price_factor,'solar_kw':solar,'bess_available_kwh':bess,'grid_emissions_kgco2_per_kwh':emissions,'charge_duration_est_min':roundn(duration,1),'energy_delivered_kwh':roundn(delivered),'estimated_cost_inr':cost,'connector_compatible':connector_ok,'label_session_outcome':('rejected_incompatible' if not connector_ok else ('complete' if R.random()<.83 else 'partial_or_timeout'))})

# Scheduler decision examples with operational state, recommendation label and rationale.
scenario_modes=['FCFS','priority','dynamic']
scenarios=[]
edge_types=['ordinary','all_bays_busy_urgent_arrival','22kw_queue_overflow','11kw_onboard_fast_bay_guard','grid_cap_exactly_met','grid_over_cap_urgent_locked','grid_over_cap_flexible_proportional','charger_fault_midrush','transformer_brownout','solar_surplus_bess_charge','emergency_16th_arrival','threshold_wait_expired','negative_slack','invalid_soc','target_below_current','connector_mismatch','no_queue','80pct_peak_cap','eco_mode','cv_taper','all_bays_idle']
for i in range(1,N_SCENARIOS+1):
    mode=R.choice(scenario_modes); e=R.choice(edge_types) if i<=len(edge_types)*180 else 'ordinary'
    capgrid=65 if e=='transformer_brownout' else 100
    urgent_kw=0; flex_req=roundn(R.uniform(5,140),1)
    occupied=R.randint(0,4); q22=R.randint(0,12); q50=R.randint(0,10)
    avail22=R.random()>.35; avail50=R.random()>.35
    soc=roundn(R.uniform(2,99),1); departure_slack=roundn(R.uniform(-20,420),1); req_power=roundn(R.choice([3.3,7.2,11,22,50]),1)
    urgency=R.random()<.15; fault_bay='none'; solar=roundn(R.uniform(0,30),1); bess=roundn(R.uniform(0,50),1)
    wait=roundn(R.uniform(0,150),1); threshold=60
    power_demand=roundn(R.uniform(15,150),1); flexible_count=R.randint(0,4)
    label='wait_queue'; rationale='No immediately eligible bay; retain in the matching queue and recompute ETA.'
    if e=='all_bays_busy_urgent_arrival': occupied=4; urgency=True; departure_slack=7; label='preempt_flexible_if_eligible'; rationale='Urgent slack is <=10 min; pause only a flexible session at >=70% SoC with >=180 min slack.'
    elif e=='22kw_queue_overflow': q22=R.randint(6,14); q50=0; avail50=True; req_power=roundn(R.choice([3.3,7.2,11,22]),1); label='transfer_to_50kw_at_vehicle_limit'; rationale='50 kW queue empty and 22 kW queue high; transfer eligible 22 kW vehicle but cap power to vehicle acceptance.'
    elif e=='11kw_onboard_fast_bay_guard': req_power=11; avail22=True; avail50=True; label='assign_22kw_ac'; rationale='Prefer free 22 kW AC bay; do not waste 50 kW DC bay for an 11 kW onboard-limited vehicle.'
    elif e=='grid_cap_exactly_met': capgrid=100; power_demand=100; label='serve_full_requested_power'; rationale='Demand equals grid cap; no throttling required.'
    elif e in ('grid_over_cap_urgent_locked','transformer_brownout'):
        urgency=True if e=='grid_over_cap_urgent_locked' else False; capgrid=65 if e=='transformer_brownout' else 100; urgent_kw=roundn(R.uniform(20,min(70,capgrid)),1); power_demand=roundn(capgrid+R.uniform(1,50),1); label='lock_urgent_throttle_flexible_proportionally'; rationale='Protect urgent power first; distribute remaining cap proportionally across flexible sessions.'
    elif e=='grid_over_cap_flexible_proportional': power_demand=roundn(R.uniform(101,150),1); label='throttle_flexible_proportionally'; rationale='Demand exceeds cap; allocate remaining budget proportional to flexible requested power.'
    elif e=='charger_fault_midrush': fault_bay='50kw_bay_1'; occupied=3; label='mark_fault_requeue_affected_sessions'; rationale='Take failed bay offline, preserve session state, requeue and redistribute to healthy compatible bays.'
    elif e=='solar_surplus_bess_charge': solar=30; bess=25; occupied=1; label='charge_bess_from_surplus_solar'; rationale='With spare midday solar and low bay demand, charge stationary storage.'
    elif e=='emergency_16th_arrival': urgency=True; departure_slack=35; occupied=4; label='preempt_eligible_flexible_session'; rationale='Emergency walk-in has 35-minute deadline; preempt eligible flexible session and assign fastest compatible bay.'
    elif e=='threshold_wait_expired': wait=75; threshold=60; label='escalate_waiting_vehicle'; rationale='Wait exceeds configured threshold; alert operator and reconsider fairness/priority.'
    elif e=='negative_slack': departure_slack=-12; urgency=True; label='urgent_fastest_compatible'; rationale='Negative slack means infeasible deadline without immediate service; prioritize and flag deadline risk.'
    elif e=='invalid_soc': soc=105; label='reject_invalid_registration'; rationale='SoC outside 0–100%; reject or quarantine input; do not schedule.'
    elif e=='target_below_current': soc=70; label='zero_energy_or_validation_prompt'; rationale='Requested target is below current SoC; no charging energy needed; confirm intent.'
    elif e=='connector_mismatch': label='reject_connector_mismatch'; rationale='No compatible connector; reject allocation and show compatible options.'
    elif e=='no_queue': q22=0;q50=0; label='idle_or_maintenance'; rationale='No demand; leave bays idle or run maintenance/solar storage policy.'
    elif e=='80pct_peak_cap': soc=76; label='cap_target_at_80_peak_offer_override'; rationale='Peak-hour battery-health/throughput policy caps target at 80%; ask before user override to 100%.'
    elif e=='eco_mode': label='eco_lowest_feasible_power'; rationale='Use lowest feasible charging rate while respecting departure feasibility and 80% eco target.'
    elif e=='cv_taper': soc=91; label='apply_cv_taper_estimate'; rationale='Above 80% SoC apply taper factor; avoid linear-duration underestimation.'
    elif e=='all_bays_idle': occupied=0; avail22=True; avail50=True; label='assign_best_compatible_idle_bay'; rationale='Assign an idle compatible bay; reserve DC fast capacity when an AC bay can meet need.'
    else:
        if urgency: label='priority_urgent' if mode!='FCFS' else 'fcfs_arrival_order'
        elif mode=='FCFS': label='fcfs_arrival_order'; rationale='Select earliest compatible arrival.'
        elif mode=='priority': label='weighted_priority_score'; rationale='Rank urgency/service class, slack, wait age, and fairness using configured weights.'
        else: label='shortest_duration_with_aging'; rationale='Prefer shorter jobs but apply wait-age threshold to prevent starvation.'
    scenarios.append({'scenario_id':f'D{i:06d}','case_type':e,'scheduling_algorithm':mode,'grid_cap_kw':capgrid,'demand_kw':power_demand,'urgent_power_kw':urgent_kw,'flexible_requested_kw':flex_req,'occupied_bays':occupied,'queue_22kw_count':q22,'queue_50kw_count':q50,'bay_22kw_available':avail22,'bay_50kw_available':avail50,'vehicle_onboard_max_kw':req_power,'vehicle_soc_pct':soc,'departure_slack_min':departure_slack,'waiting_min':wait,'waiting_threshold_min':threshold,'is_urgent':urgency,'faulted_bay':fault_bay,'solar_generation_kw':solar,'bess_available_kwh':bess,'recommended_action':label,'decision_rationale':rationale})

# Queue ETA training rows derived from session service-time mix
queue_rows=[]
for i in range(1,5001):
    lane=R.choice(['22kw','50kw']); n=R.randint(0,15); own=R.randint(0,n); concurrent=R.randint(0,4); gridcap=R.choice([65,100,125]); mode=R.choice(scenario_modes)
    avg=R.uniform(18,100) if lane=='50kw' else R.uniform(10,70)
    eta=own*avg/max(1,1+concurrent*.35)
    threshold=60; eligible=R.random()>.08
    if not eligible: eta=None
    queue_rows.append({'queue_snapshot_id':f'Q{i:05d}','bay_lane':lane,'vehicles_ahead_same_lane':own,'queue_length_same_lane':n,'active_compatible_sessions':concurrent,'grid_cap_kw':gridcap,'scheduling_algorithm':mode,'mean_service_time_ahead_min':roundn(avg,1),'compatible_bay_available':eligible,'estimated_wait_min':None if eta is None else roundn(eta,1),'threshold_wait_min':threshold,'predicted_threshold_breach':None if eta is None else eta>threshold})

# Interval telemetry: sampled sessions, power cap and carbon factors
telemetry=[]
for i in range(1,5001):
    dt=UTC+timedelta(minutes=15*i); hour=dt.hour; solar=roundn(max(0,30*math.sin(math.pi*(hour-6)/12)+R.gauss(0,2)) if 6<=hour<=18 else 0,1)
    gridcap=65 if R.random()<.04 else 100; bess_charge=roundn(R.uniform(0,20) if solar>12 else 0,1); bess_discharge=roundn(R.uniform(0,25) if hour>=17 and R.random()<.4 else 0,1)
    demand=roundn(R.uniform(0,125),1); emissions=roundn(max(.18,.78-.02*solar+(.08 if hour>=18 else 0)),3)
    telemetry.append({'timestamp':iso(dt),'grid_cap_kw':gridcap,'requested_demand_kw':demand,'solar_generation_kw':solar,'bess_charge_kw':bess_charge,'bess_discharge_kw':bess_discharge,'utility_import_kw':roundn(max(0,demand-solar-bess_discharge+bess_charge),1),'grid_emissions_kgco2_per_kwh':emissions,'grid_cap_exceeded':demand>gridcap})

# Explicit data-quality/registration boundary cases
validation=[
 {'test_id':'V001','field':'current_soc_pct','value':-1,'expected':'reject_out_of_range'},
 {'test_id':'V002','field':'current_soc_pct','value':100,'expected':'accept_boundary'},
 {'test_id':'V003','field':'target_soc_pct','value':0,'expected':'reject_or_noop_policy'},
 {'test_id':'V004','field':'target_soc_pct','value':100,'expected':'accept_with_taper_estimate'},
 {'test_id':'V005','field':'target_soc_pct','value':65,'expected':'reject_target_below_current_if_current_70'},
 {'test_id':'V006','field':'battery_capacity_kwh','value':0,'expected':'reject_nonpositive_capacity'},
 {'test_id':'V007','field':'onboard_max_kw','value':11,'expected':'cap_vehicle_power_at_11_kw'},
 {'test_id':'V008','field':'connector','value':'UNKNOWN','expected':'reject_incompatible_connector'},
 {'test_id':'V009','field':'vehicle_id','value':'EVcar0001 duplicate','expected':'reject_duplicate_id'},
 {'test_id':'V010','field':'departure_time','value':'before_arrival','expected':'flag_invalid_deadline'},
 {'test_id':'V011','field':'requested_energy_kwh','value':None,'expected':'derive_from_capacity_and_soc'},
 {'test_id':'V012','field':'tariff','value':-1,'expected':'reject_invalid_tariff'},
 {'test_id':'V013','field':'grid_cap_kw','value':0,'expected':'no_power_and_escalate'},
 {'test_id':'V014','field':'battery_temp_c','value':50,'expected':'thermal_safety_derate_or_stop'},
 {'test_id':'V015','field':'arrival_time','value':None,'expected':'reject_or_timestamp_on_ingest'},
]
wr_csv('vehicles.csv',vehicles); wr_csv('charging_sessions.csv',sessions); wr_csv('scheduler_scenarios.csv',scenarios); wr_csv('queue_eta.csv',queue_rows); wr_csv('grid_telemetry.csv',telemetry); wr_csv('validation_edge_cases.csv',validation)
# JSONL class-style vehicle records to plug into Python prototype
with (OUT/'vehicles.jsonl').open('w',encoding='utf-8') as f:
    for row in vehicles: f.write(json.dumps(row,separators=(',',':'))+'\n')
# one consolidated JSON sample/manifest for registration persistence format
(OUT/'vehicle_registry.json').write_text(json.dumps({'schema_version':'1.0','vehicles':vehicles},indent=2),encoding='utf-8')
print(f'Generated {len(vehicles)} vehicles, {len(sessions)} sessions, {len(scenarios)} decision scenarios, {len(queue_rows)} queue snapshots, {len(telemetry)} telemetry rows, {len(validation)} validation cases.')
