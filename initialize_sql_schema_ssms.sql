/*
  JSW PR-to-PO Control Tower - SQL Server finalized schema (v0001-v0005)
  Review target database and take the normal backup before execution.
  Intended for a fresh/empty CPTControlTower database.
  Does not create the database and does not import report rows.
*/
USE [CPTControlTower];
SET NOCOUNT ON;
SET XACT_ABORT ON;

IF DB_NAME() <> N'CPTControlTower'
    THROW 51000, 'Select the existing CPTControlTower database before running this script.', 1;

BEGIN TRY
    BEGIN TRANSACTION;

    IF SCHEMA_ID(N'dbo') IS NULL
        EXEC(N'CREATE SCHEMA dbo');

    IF OBJECT_ID(N'dbo.schema_migrations', N'U') IS NULL
    CREATE TABLE dbo.schema_migrations (
        version BIGINT NOT NULL PRIMARY KEY,
        name NVARCHAR(450) NOT NULL,
        checksum NVARCHAR(450) NOT NULL,
        applied_at NVARCHAR(450) NOT NULL,
        duration_ms BIGINT NOT NULL DEFAULT (0)
    );

    IF OBJECT_ID(N'dbo.snapshot_runs', N'U') IS NULL
    CREATE TABLE dbo.snapshot_runs (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        report_date NVARCHAR(450) NOT NULL UNIQUE,
        file_name NVARCHAR(450) NOT NULL,
        imported_at NVARCHAR(450) NOT NULL,
        pending_rows BIGINT NULL DEFAULT (0),
        po_rows BIGINT NULL DEFAULT (0),
        nfa_rows BIGINT NULL DEFAULT (0),
        file_hash NVARCHAR(450) NULL,
        file_size BIGINT NULL,
        file_mtime_ns BIGINT NULL,
        pending_source_rows BIGINT NULL DEFAULT (0),
        pending_skipped_rows BIGINT NULL DEFAULT (0),
        po_source_rows BIGINT NULL DEFAULT (0),
        po_skipped_rows BIGINT NULL DEFAULT (0),
        nfa_source_rows BIGINT NULL DEFAULT (0),
        nfa_skipped_rows BIGINT NULL DEFAULT (0)
    );

    IF OBJECT_ID(N'dbo.pending_tasks', N'U') IS NULL
    CREATE TABLE dbo.pending_tasks (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        snapshot_id BIGINT NOT NULL,
        flag NVARCHAR(450) NULL, project_id NVARCHAR(450) NULL,
        rfq NVARCHAR(450) NULL, sourcing NVARCHAR(450) NULL,
        location NVARCHAR(450) NULL, business NVARCHAR(450) NULL,
        plant NVARCHAR(64) NULL, step_name NVARCHAR(450) NULL,
        pr_number NVARCHAR(64) NULL, project_owner NVARCHAR(450) NULL,
        begin_date NVARCHAR(450) NULL, task_start_date NVARCHAR(450) NULL,
        tat_status NVARCHAR(450) NULL, task_owner NVARCHAR(450) NULL,
        state NVARCHAR(450) NULL, report NVARCHAR(450) NULL,
        tat_days BIGINT NULL, total_days BIGINT NULL,
        pr_creator NVARCHAR(450) NULL, pr_creator_name NVARCHAR(450) NULL,
        pr_value FLOAT NULL, storage_location_code NVARCHAR(64) NULL,
        storage_location NVARCHAR(450) NULL,
        aggregation_flag NVARCHAR(450) NULL, consolidation_flag NVARCHAR(450) NULL,
        purchasing_group NVARCHAR(450) NULL, pac NVARCHAR(450) NULL,
        material_group NVARCHAR(450) NULL, description NVARCHAR(MAX) NULL,
        pr_document_type NVARCHAR(450) NULL
    );

    IF OBJECT_ID(N'dbo.po_records', N'U') IS NULL
    CREATE TABLE dbo.po_records (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        snapshot_id BIGINT NOT NULL,
        flag NVARCHAR(450) NULL, project_id NVARCHAR(450) NULL,
        rfq NVARCHAR(450) NULL, sourcing NVARCHAR(450) NULL,
        location NVARCHAR(450) NULL, business NVARCHAR(450) NULL,
        plant NVARCHAR(64) NULL, pr_number NVARCHAR(64) NULL,
        pr_creator NVARCHAR(450) NULL, pr_creator_name NVARCHAR(450) NULL,
        pr_value FLOAT NULL, aggregation_flag NVARCHAR(450) NULL,
        consolidation_flag NVARCHAR(450) NULL, project_start_date NVARCHAR(450) NULL,
        state NVARCHAR(450) NULL, po_number NVARCHAR(450) NULL,
        po_creator_id NVARCHAR(450) NULL, po_creator NVARCHAR(450) NULL,
        po_date NVARCHAR(450) NULL, gbs_po_flag NVARCHAR(450) NULL,
        report NVARCHAR(450) NULL, po_count BIGINT NULL,
        purchasing_group NVARCHAR(450) NULL, pac NVARCHAR(450) NULL,
        material_group NVARCHAR(450) NULL, description NVARCHAR(MAX) NULL,
        pr_document_type NVARCHAR(450) NULL
    );

    IF OBJECT_ID(N'dbo.emergency_cases', N'U') IS NULL
    CREATE TABLE dbo.emergency_cases (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        s_no BIGINT NULL,
        tracking_number NVARCHAR(64) NULL,
        pr_number NVARCHAR(64) NULL,
        pr_creator_name NVARCHAR(450) NULL,
        pr_date NVARCHAR(64) NULL,
        pr_release_date NVARCHAR(64) NULL,
        requisitioner_name NVARCHAR(450) NULL,
        storage_location NVARCHAR(450) NULL,
        department NVARCHAR(450) NULL,
        material NVARCHAR(64) NULL,
        material_description NVARCHAR(MAX) NULL,
        pr_qty FLOAT NULL,
        total_pr_value FLOAT NULL,
        po_number NVARCHAR(64) NULL,
        po_status NVARCHAR(450) NULL,
        po_date NVARCHAR(64) NULL,
        vendor NVARCHAR(64) NULL,
        vendor_name NVARCHAR(450) NULL,
        plant NVARCHAR(64) NULL,
        purchase_group NVARCHAR(64) NULL,
        current_status NVARCHAR(450) NULL,
        updated_at NVARCHAR(64) NULL
    );

    IF OBJECT_ID(N'dbo.department_storage_master', N'U') IS NULL
    CREATE TABLE dbo.department_storage_master (
        plant_code NVARCHAR(64) NOT NULL,
        storage_location_code NVARCHAR(64) NOT NULL,
        storage_location_name NVARCHAR(450) NOT NULL DEFAULT (N''),
        department NVARCHAR(450) NOT NULL,
        location_name NVARCHAR(450) NOT NULL DEFAULT (N''),
        supply_pending_rows BIGINT NOT NULL DEFAULT (0),
        mapping_status NVARCHAR(450) NOT NULL DEFAULT (N'CONFIRMED'),
        reviewer_comments NVARCHAR(450) NOT NULL DEFAULT (N''),
        master_version NVARCHAR(450) NOT NULL,
        CONSTRAINT PK_department_storage_master PRIMARY KEY (plant_code, storage_location_code)
    );

    IF OBJECT_ID(N'dbo.supply_creator_master', N'U') IS NULL
    CREATE TABLE dbo.supply_creator_master (
        creator_name NVARCHAR(450) COLLATE Latin1_General_100_CI_AS NOT NULL PRIMARY KEY,
        status NVARCHAR(450) NOT NULL DEFAULT (N'ACTIVE'),
        source NVARCHAR(450) NOT NULL DEFAULT (N'MANUAL'),
        first_seen NVARCHAR(450) NOT NULL,
        updated_at NVARCHAR(450) NOT NULL
    );

    IF OBJECT_ID(N'dbo.dashboard_users', N'U') IS NULL
    CREATE TABLE dbo.dashboard_users (
        employee_id NVARCHAR(450) COLLATE Latin1_General_100_CI_AS NOT NULL PRIMARY KEY,
        display_name NVARCHAR(450) NOT NULL DEFAULT (N''),
        role NVARCHAR(450) NOT NULL,
        department NVARCHAR(450) NOT NULL DEFAULT (N''),
        plant_codes_json NVARCHAR(450) NOT NULL DEFAULT (N'[]'),
        active BIGINT NOT NULL DEFAULT (1),
        updated_at NVARCHAR(450) NOT NULL,
        email NVARCHAR(320) COLLATE Latin1_General_100_CI_AS NOT NULL DEFAULT (N'')
    );

    IF OBJECT_ID(N'dbo.dashboard_config', N'U') IS NULL
    CREATE TABLE dbo.dashboard_config (
        config_key NVARCHAR(450) COLLATE Latin1_General_100_CI_AS NOT NULL PRIMARY KEY,
        config_value NVARCHAR(MAX) NOT NULL
    );

    IF OBJECT_ID(N'dbo.app_meta', N'U') IS NULL
    CREATE TABLE dbo.app_meta (
        meta_key NVARCHAR(450) COLLATE Latin1_General_100_CI_AS NOT NULL PRIMARY KEY,
        meta_value NVARCHAR(450) NOT NULL
    );

    IF OBJECT_ID(N'dbo.config_audit_log', N'U') IS NULL
    CREATE TABLE dbo.config_audit_log (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        revision BIGINT NOT NULL,
        actor_employee_id NVARCHAR(450) NULL,
        actor_role NVARCHAR(450) NULL,
        action NVARCHAR(450) NOT NULL,
        changed_at NVARCHAR(450) NOT NULL,
        old_value NVARCHAR(MAX) NULL,
        new_value NVARCHAR(MAX) NULL
    );

    IF OBJECT_ID(N'dbo.auth_sessions', N'U') IS NULL
    CREATE TABLE dbo.auth_sessions (
        token_hash NVARCHAR(450) COLLATE Latin1_General_100_CI_AS NOT NULL PRIMARY KEY,
        user_json NVARCHAR(MAX) NOT NULL,
        expires_at NVARCHAR(450) NOT NULL,
        created_at NVARCHAR(450) NOT NULL,
        employee_key NVARCHAR(64) NULL,
        last_seen_at NVARCHAR(450) NULL,
        last_activity_at NVARCHAR(450) NULL
    );

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.pending_tasks') AND name=N'idx_pending_snapshot_pr')
        CREATE INDEX idx_pending_snapshot_pr ON dbo.pending_tasks(snapshot_id,pr_number);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.pending_tasks') AND name=N'idx_pending_pr_creator_lookup')
        CREATE INDEX idx_pending_pr_creator_lookup ON dbo.pending_tasks(pr_number);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.po_records') AND name=N'idx_po_snapshot_pr')
        CREATE INDEX idx_po_snapshot_pr ON dbo.po_records(snapshot_id,pr_number);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.po_records') AND name=N'idx_po_pr_creator_lookup')
        CREATE INDEX idx_po_pr_creator_lookup ON dbo.po_records(pr_number);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.pending_tasks') AND name=N'idx_pending_pr_snapshot_history')
        CREATE INDEX idx_pending_pr_snapshot_history ON dbo.pending_tasks(pr_number,snapshot_id);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.po_records') AND name=N'idx_po_pr_snapshot_history')
        CREATE INDEX idx_po_pr_snapshot_history ON dbo.po_records(pr_number,snapshot_id);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.pending_tasks') AND name=N'idx_pending_snapshot_owner')
        CREATE INDEX idx_pending_snapshot_owner ON dbo.pending_tasks(snapshot_id,task_owner);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.pending_tasks') AND name=N'idx_pending_snapshot_storage')
        CREATE INDEX idx_pending_snapshot_storage ON dbo.pending_tasks(snapshot_id,storage_location);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.pending_tasks') AND name=N'idx_pending_snapshot_plant')
        CREATE INDEX idx_pending_snapshot_plant ON dbo.pending_tasks(snapshot_id,plant);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.pending_tasks') AND name=N'idx_pending_snapshot_creator')
        CREATE INDEX idx_pending_snapshot_creator ON dbo.pending_tasks(snapshot_id,pr_creator_name);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.pending_tasks') AND name=N'idx_pending_snapshot_stage')
        CREATE INDEX idx_pending_snapshot_stage ON dbo.pending_tasks(snapshot_id,step_name);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.po_records') AND name=N'idx_po_snapshot_creator')
        CREATE INDEX idx_po_snapshot_creator ON dbo.po_records(snapshot_id,pr_creator_name);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.pending_tasks') AND name=N'idx_pending_snapshot_biz_plant')
        CREATE INDEX idx_pending_snapshot_biz_plant ON dbo.pending_tasks(snapshot_id,business,plant);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.po_records') AND name=N'idx_po_snapshot_biz_pr')
        CREATE INDEX idx_po_snapshot_biz_pr ON dbo.po_records(snapshot_id,business,pr_number);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.emergency_cases') AND name=N'idx_emergency_pr')
        CREATE INDEX idx_emergency_pr ON dbo.emergency_cases(pr_number);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.emergency_cases') AND name=N'idx_emergency_dept')
        CREATE INDEX idx_emergency_dept ON dbo.emergency_cases(department);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.emergency_cases') AND name=N'idx_emergency_status')
        CREATE INDEX idx_emergency_status ON dbo.emergency_cases(current_status);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.department_storage_master') AND name=N'idx_department_storage_department')
        CREATE INDEX idx_department_storage_department ON dbo.department_storage_master(department);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.department_storage_master') AND name=N'idx_department_storage_code')
        CREATE INDEX idx_department_storage_code ON dbo.department_storage_master(plant_code,storage_location_code);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.dashboard_users') AND name=N'idx_dashboard_users_email')
        CREATE INDEX idx_dashboard_users_email ON dbo.dashboard_users(email);
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.auth_sessions') AND name=N'idx_auth_sessions_employee')
        CREATE INDEX idx_auth_sessions_employee ON dbo.auth_sessions(employee_key);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.auth_sessions') AND name=N'idx_auth_sessions_employee_unique')
        CREATE UNIQUE INDEX idx_auth_sessions_employee_unique ON dbo.auth_sessions(employee_key) WHERE employee_key IS NOT NULL;
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.dashboard_users') AND name=N'idx_dashboard_users_email_unique')
        CREATE UNIQUE INDEX idx_dashboard_users_email_unique ON dbo.dashboard_users(email) WHERE email IS NOT NULL AND email <> N'';
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.dashboard_users') AND name=N'idx_dashboard_users_single_active_super_admin')
        CREATE UNIQUE INDEX idx_dashboard_users_single_active_super_admin ON dbo.dashboard_users(role) WHERE active=1 AND role=N'SUPER_ADMIN';

    IF NOT EXISTS (SELECT 1 FROM dbo.dashboard_config WHERE config_key=N'supply_defaults')
        INSERT INTO dbo.dashboard_config(config_key,config_value) VALUES(N'supply_defaults',N'{"vertical":"supply","business":["JSW Steel Ltd.","JSW Green Steel Ltd."],"locations":["Dolvi","Salav","Anjar Gujrat"],"plants":["1007","1020","1021","9041","9042","1029","1811"],"plant_groups":{"Dolvi":["1007","1020","1021","9041","9042"],"Anjar Gujrat":["1029"],"Salav":["1811"]},"plant_defaults_configured":true,"missing_creator_policy":"preserve_dash_and_classify_by_current_workflow_task","creators":["Gourav Kulaste","Gunasree Addanki","Hiranmayi Toutam","Kunwar Adhiraj Singh","Mahesh V Todkar","Priyanka K Yengandalwar","Roydane Viegas","Sayali Temkar","Tejas Narsale","Vandhana Karri","Yuti Rajurkar","Vivek Sawant","Pooja Patil","Sagar Gupta"]}');

    IF NOT EXISTS (SELECT 1 FROM dbo.dashboard_config WHERE config_key=N'department_mapping')
        INSERT INTO dbo.dashboard_config(config_key,config_value) VALUES(N'department_mapping',N'{"mapping_version":"plant1007-final-20261202-v1","assignments":{"CSSMS2MECH":"SMS 2","CSBFMECH":"BF 1","CSSMS2EA":"SMS 2","CSPELLET2EA":"Pellet Plant 2","CSGSHRD":"HR","CSHSM2MECH":"HSM 2","CSBF2ELECTRICL":"BF 2","CSOXEA":"Oxygen","CSCOKE2ELECT":"Coke Oven 2","CSBF2MECHANICL":"BF  2","CENTRALIZEDEA":"CEMD","CSHSM2ELEC":"HSM 2","CSMRSS":"MRSS","CSHSMINST":"SMS 1","PELLETELECTRICL":"Pellet Plant 1","REFSTOREBAY1":"Store","CSCOKE2MECH":"Coke Oven 2","COKEMECHANICAL":"Coke Oven 1","CSRMHSEA":"RMHS","RHMSELECTRICAL":"RMHS","RMHSELECTRICAL":"RMHS","RMHSMECHANICAL":"RMHS","CSMILMECH":"CSP Mill","PELLETMECHNICAL":"Pellet Plant 1","CSMILEA":"CSP Mill","CSSMSMECH":"SMS 1","CSCEMD":"CEMD","CSPELLET2MECH":"Pellet Plant 2","CSLCP567EA":"LCP 567","CSSP2ELECAUTM":"Sinter Plant 2","CSMILLLAB":"CSP Mill","CSBRMMECHMAINT":"Bar Mill","CSSINTEA":"Sinter Plant 1","CSUTILITY":"Utility","CSBRMELECINST":"Bar Mill","CSRMHSMECH":"RMHS","CSBFINST":"BF 1","CSENERGYMGMNT":"EMD","CSCASTMECH":"CSP Caster","CSLCPEA":"LCP 1-4","CSSMS2CASTMSS":"SMS 2","CSPPEA":"Pellet Plant 1","CSBFELT":"BF 1","CSSIPMECH":"SIP","CSCRANEELECP2":"Crane Maintenance","CSPPMECH":"PP 1","CSSIPINST":"SIP","CSCASTEA":"CSP Caster","CSCRS":"CRS","CSSTORESDEPT":"Store","CSHSM2OPER":"HSM 2","CSSIPEA":"SIP","CSARS":"ARS","COKECK1MECHANI":"Coke Oven 1","CSSINTMECH":"Sinter Plant 1","CSBCMECHMAINT":"Billet Caster","CSBFLAB":"LAB","CSCRANMECH":"Crane Maintenance","CSSP2MECHMAINT":"Sinter Plant 2","CSBRMOPERATION":"Bar Mill","CSCOKE2LAB":"Coke Oven 2","CSCRANEMECHP2":"Crane Maintenance","CSTLRS":"Loco Track","CSLCP567MECH":"LCP 567","CSROLLSHOP":"SMS 1","CSBCELECINST":"Billet Caster","CSLCPMECH":"LCP 1-4","CSSMS2OPR":"SMS 2","CSUTILITYPH2":"Utility Oven 2","CSCMEA":"Utility","CSMSEG":"CSP Mill","CSBF2OPERATION":"BF 2","CSCMD":"CMMD","COKEELECTIRCAL":"Coke Oven 1","CSCMMD":"CMMD","CSRAILYARD":"Loco Track","CSSMSOPR":"SMS 1","CSBFOPR":"BF 1","CSBRMROLLSHOP":"Bar Mill","LAB":"LAB","CSFIRESAFETY":"Safety","CSCDQ1ELECT":"Coke Oven 1","CSMILOPR":"CSP Mill","CSCASTOPR":"CSP Caster","ENVRNMENTLAB":"LAB","CSCOKE2OPRN":"Coke Oven 2","CSTUNNELFURN":"CSM Mill","PELLETP1MECHN":"Pellet Plant 1","CSIT":"IT","PELLETOPERATION":"Pellet Plant 1","COKEOPERATION":"Coke Oven 1","CSSIPOPR":"SIP","SUBPELLET2OPRN":"Pellet Plant 2","CSLCP567OPRN":"LCP 567","CSPELLET2OPRN":"Pellet Plant 2","SUBHORTI":"Horticulture","CSUTILTYELEP2":"Utility","CSBCOPERATION":"Billet Caster","CSSP2OPERATION":"Sinter Plant 2","CSSECURITY":"Security","CSLCPOPR":"LCP 1-4","CSSINTOPR":"Sinter Plant 1","CSHORTICULTURE":"Horticulture","CSLFMECH":"SMS 1","CSSMSEA":"SMS 1","CSRMHSOPR":"RMHS","OXYGENLIQGAS":"Oxygen","SUBBFELTINST":"BF 1","SUBBOF3ELEC":"BOF 3","SUBSMSEA":"SMS 1","SUBSTRHSM2ELEC":"HSM 2","RMHS ELECTRICAL":"RMHS","RMHS MECHANICAL":"RMHS","COKE MECHANICAL":"Coke Oven 1"},"unmapped":["BF3PROJECT","CONVEYORMAINT","CSCBPOPRATION","CSCTL","CSDRAWING","CSMPPGCICJSW","DONOTUSE","HOSEBANK","JSWPROJECTSTR","NA","SCRAPYARDGEN","SITEUNLOADMATL","SUBAGGLOCAPEX","SUBSTRELECCPP4","SUBSTRMECHCPP4"]}');

    IF NOT EXISTS (SELECT 1 FROM dbo.dashboard_config WHERE config_key=N'department_master_version')
        INSERT INTO dbo.dashboard_config(config_key,config_value) VALUES(N'department_master_version',N'"jsw-supply-department-master-2026-12-12-v1"');

    IF NOT EXISTS (SELECT 1 FROM dbo.app_meta WHERE meta_key=N'config_revision')
        INSERT INTO dbo.app_meta(meta_key,meta_value) VALUES(N'config_revision',N'1');
    IF NOT EXISTS (SELECT 1 FROM dbo.app_meta WHERE meta_key=N'data_revision')
        INSERT INTO dbo.app_meta(meta_key,meta_value) VALUES(N'data_revision',N'0');

    MERGE dbo.department_storage_master AS target
    USING (VALUES
        (N'1029', N'1104', N'APCM-Oper_(Nex)', N'Anjar Gujrat', N'Anjar Gujrat', 618, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1216', N'REF STORE  BAY-1', N'Refractory', N'Dolvi', 114, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1241', N'CS-ARS', N'ARS', N'Dolvi', 56, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1242', N'CS-BF ELT', N'BF 1', N'Dolvi', 84, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1245', N'CS-BF MECH', N'BF 1', N'Dolvi', 488, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1246', N'CS-BF INST', N'BF 1', N'Dolvi', 133, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1247', N'CS-BF-OPR', N'BF 1', N'Dolvi', 31, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1248', N'CS-CAST-E&A', N'CSP Caster', N'Dolvi', 54, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1249', N'CS-CAST-MECH', N'CSP Caster', N'Dolvi', 115, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1250', N'CS-CAST-OPR', N'CSP Caster', N'Dolvi', 26, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1251', N'CS-CEMD', N'Central Maintenance', N'Dolvi', 135, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1252', N'CS-CRS', N'CRS', N'Dolvi', 83, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1253', N'CS-CMMD', N'Central Maintenance', N'Dolvi', 55, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1254', N'CS-CMD', N'Central Maintenance', N'Dolvi', 32, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1255', N'CS-CRAN MECH', N'Crane Maintenance', N'Dolvi', 48, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1256', N'CS-CTL', N'CSP Mill', N'Dolvi', 23, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1257', N'CS-FIRE SAFETY', N'Fire & Safety', N'Dolvi', 18, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1260', N'CS-LCP-E&A', N'LCP 1-4', N'Dolvi', 98, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1261', N'CS-LCP-MECH', N'LCP 1-4', N'Dolvi', 131, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1262', N'CS-LCP OPR', N'LCP 1-4', N'Dolvi', 6, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1263', N'CS-MILE&A', N'CSP Mill', N'Dolvi', 108, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1264', N'CS-MILMECH', N'CSP Mill', N'Dolvi', 188, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1265', N'CS-MILOPR', N'CSP Mill', N'Dolvi', 19, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1266', N'CS-MSEG', N'CSP Mill', N'Dolvi', 45, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1268', N'CS-OXE&A', N'TPML', N'Dolvi', 157, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1269', N'CS-MRSS', N'Power Distribution', N'Dolvi', 145, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1271', N'CS-RMHS-E&A', N'RMHS', N'Dolvi', 140, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1272', N'CS-RMHS-MECH', N'RMHS', N'Dolvi', 123, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1273', N'CS-RMHS-OPR', N'RMHS', N'Dolvi', 1, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1274', N'CS-SINT-MECH', N'Sinter Plant 1', N'Dolvi', 50, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1275', N'CS-SINT-E&A', N'Sinter Plant 1', N'Dolvi', 58, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1276', N'CS-SINT-OPR', N'Sinter Plant 1', N'Dolvi', 8, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1277', N'CS-SIP-E&A', N'SIP', N'Dolvi', 42, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1278', N'CS-SIP-INST', N'SIP', N'Dolvi', 100, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1279', N'CS-SIP-MECH', N'SIP', N'Dolvi', 57, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1280', N'CS-SIP-OPR', N'SIP', N'Dolvi', 23, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1281', N'CS-SMS-E&A', N'SMS 1', N'Dolvi', 1, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1282', N'CS-SMS-MECH', N'SMS 1', N'Dolvi', 156, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1283', N'CS-SMS-OPR', N'SMS 1', N'Dolvi', 39, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1284', N'CS-HSM-INST', N'SMS 1', N'Dolvi', 199, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1285', N'CS-LF-MECH', N'SMS 1', N'Dolvi', 2, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1291', N'CS-ROLL-SHOP', N'CSM Mill', N'Dolvi', 42, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1292', N'CS-UTILITY', N'Central Utility', N'Dolvi', 99, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1293', N'CS-PP MECH', N'Pellet Plant 1', N'Dolvi', 131, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1294', N'CS-PP E&A', N'Pellet Plant 1', N'Dolvi', 97, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1295', N'CS-IT', N'IT', N'Dolvi', 10, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1297', N'CS-SECURITY', N'Security', N'Dolvi', 4, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1298', N'CENTRALIZED E&A', N'Central Maintenance', N'Dolvi', 118, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1320', N'CS_TLRS', N'Central Maintenance', N'Dolvi', 32, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1321', N'CS_DRAWING', N'Re-Engineering', N'Dolvi', 14, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1322', N'ENVRNMENT LAB', N'LAB', N'Dolvi', 17, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1323', N'CS_CMEA', N'Crane Maintenance', N'Dolvi', 14, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1325', N'CS_GS&HRD', N'Admin', N'Dolvi', 44, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1328', N'CS-HORTICULTURE', N'Horticulture', N'Dolvi', 1, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1329', N'CS_TUNNEL FURN', N'CSP Mill', N'Dolvi', 28, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1331', N'CS-BF LAB', N'LAB', N'Dolvi', 98, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1333', N'CS-RAILYARD', N'Rail Yard', N'Dolvi', 38, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1338', N'CS-MILL LAB', N'LAB', N'Dolvi', 100, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1339', N'CS-Energy Mgmnt', N'EMD', N'Dolvi', 99, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1341', N'CS-SP2-MECHMAINT', N'Sinter Plant 2', N'Dolvi', 56, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1342', N'CS-SP2-OPERATION', N'Sinter Plant 2', N'Dolvi', 13, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1343', N'CS-SP2-ELEC&AUTM', N'Sinter Plant 2', N'Dolvi', 89, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1344', N'CS-STORES DEPT', N'Store', N'Dolvi', 25, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1354', N'CS-SMS2-CAST-MSS', N'SMS 2', N'Dolvi', 84, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1356', N'CS-HSM2_OPER', N'HSM 2', N'Dolvi', 57, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1357', N'CS-HSM2_ELEC', N'HSM 2', N'Dolvi', 152, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1358', N'CS-HSM2_MECH', N'HSM 2', N'Dolvi', 233, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1359', N'CS-BF2-OPERATION', N'BF 2', N'Dolvi', 40, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1360', N'CS-BF2-MECHANICL', N'BF 2', N'Dolvi', 274, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1361', N'CS-BF2-ELECTRICL', N'BF 2', N'Dolvi', 266, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1362', N'CS-PELLET2_E&A', N'Pellet Plant 2', N'Dolvi', 173, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1363', N'CS-CRANE MECH-P2', N'Crane Maintenance', N'Dolvi', 50, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1364', N'CS-UTILTY ELE-P2', N'Central Utility', N'Dolvi', 13, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1365', N'CS-SMS2-E&A', N'SMS 2', N'Dolvi', 119, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1366', N'CS-SMS2-MECH', N'SMS 2', N'Dolvi', 175, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1367', N'CS-SMS2-OPR', N'SMS 2', N'Dolvi', 47, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1368', N'CS-CRANE ELEC-P2', N'Crane Maintenance', N'Dolvi', 107, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1369', N'CS-PELLET2_MECH', N'Pellet Plant 2', N'Dolvi', 231, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1370', N'CS-PELLET2_OPRN', N'Pellet Plant 2', N'Dolvi', 25, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1371', N'CS-COKE2_ELECT', N'Coke Oven 2', N'Dolvi', 274, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1372', N'CS-COKE2_MECH', N'Coke Oven 2', N'Dolvi', 244, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1373', N'CS-COKE2_OPRN', N'Coke Oven 2', N'Dolvi', 12, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1374', N'CS-LCP567_E&A', N'LCP 567', N'Dolvi', 59, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1375', N'CS-LCP567_MECH', N'LCP 567', N'Dolvi', 72, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1376', N'CS-LCP567_OPRN', N'LCP 567', N'Dolvi', 10, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1379', N'CS-UTILITY PH2', N'Central Utility', N'Dolvi', 41, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1388', N'CS-COKE2_LAB', N'LAB', N'Dolvi', 62, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1389', N'CS-CDQ-1 Elect', N'Coke Oven 1', N'Dolvi', 21, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1441', N'CS-BRM-OPERATION', N'Bar Mill', N'Dolvi', 53, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1442', N'CS-BRM-ELEC&INST', N'Bar Mill', N'Dolvi', 79, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1443', N'CS-BRM-MECHMAINT', N'Bar Mill', N'Dolvi', 97, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1445', N'CS-BRM-ROLL SHOP', N'Bar Mill', N'Dolvi', 32, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1447', N'CS-BC-OPERATION', N'Billet Caster', N'Dolvi', 13, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1448', N'CS-BC-ELEC&INST', N'Billet Caster', N'Dolvi', 8, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'1449', N'CS-BC-MECHMAINT', N'Billet Caster', N'Dolvi', 85, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'2508', N'COKE ELECTIRCAL-', N'Coke Oven 1', N'Dolvi', 30, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'2531', N'PELLET OPERATION', N'Pellet Plant 1', N'Dolvi', 5, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'2584', N'COKE OPERATION', N'Coke Oven 1', N'Dolvi', 3, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'2586', N'PELLET-P1  MECHN', N'Pellet Plant 1', N'Dolvi', 15, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'2597', N'COKE-CK1 MECHANI', N'Coke Oven 1', N'Dolvi', 21, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'2598', N'COKE ELECTIRCAL-', N'Coke Oven 1', N'Dolvi', 1, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'2613', N'COKE-CK1 MECHANI', N'Coke Oven 1', N'Dolvi', 73, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'2615', N'PELLET ELECTRICL', N'Pellet Plant 1', N'Dolvi', 82, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'2617', N'COKE OPERATION', N'Coke Oven 1', N'Dolvi', 2, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'2619', N'PELLET-P1  MECHN', N'Pellet Plant 1', N'Dolvi', 13, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'2931', N'LAB', N'LAB', N'Dolvi', 1, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'3481', N'SUBSTR-HSM2-ELEC', N'HSM 2', N'Dolvi', 1, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'3520', N'SUB-HORTI', N'Horticulture', N'Dolvi', 13, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'3539', N'SUB-BF ELT &INST', N'BF 1', N'Dolvi', 1, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'3580', N'SUB-SMS-E&A', N'SMS 1', N'Dolvi', 1, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'3597', N'SUB_PELLET2_OPRN', N'Pellet Plant 2', N'Dolvi', 29, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1007', N'3612', N'Conveyor Maint', N'Conveyor Maintenance', N'Dolvi', 3, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1020', N'1325', N'CS_GS&HRD', N'Admin', N'Dolvi', 1, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1020', N'2586', N'PELLET MECHNICAL', N'Pellet Plant 1', N'Dolvi', 101, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1020', N'2587', N'PELLET ELECTRICL', N'Pellet Plant 1', N'Dolvi', 58, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1020', N'2588', N'PELLET OPERATION', N'Pellet Plant 1', N'Dolvi', 13, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1020', N'2589', N'RMHS MECHANICAL', N'RMHS', N'Dolvi', 3, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1020', N'2593', N'RMHS ELECTRICAL', N'RMHS', N'Dolvi', 15, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1020', N'2597', N'COKE MECHANICAL', N'Coke Oven 1', N'Dolvi', 1, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1020', N'2609', N'LAB', N'LAB', N'Dolvi', 13, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1020', N'RMH5', N'RMHS -PELL YARD', N'RMHS', N'Dolvi', 1, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1021', N'1216', N'REF STORE  BAY-1', N'Refractory', N'Dolvi', 16, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1021', N'1325', N'CS_GS&HRD', N'Admin', N'Dolvi', 1, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1021', N'2584', N'COKE OPERATION', N'Coke Oven 1', N'Dolvi', 11, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1021', N'2597', N'COKE MECHANICAL', N'Coke Oven 1', N'Dolvi', 46, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1021', N'2598', N'COKE ELECTIRCAL', N'Coke Oven 1', N'Dolvi', 27, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1021', N'2609', N'LAB', N'LAB', N'Dolvi', 21, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'9041', N'1268', N'CS-OXE&A', N'TPML', N'Dolvi', 38, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'9041', N'1348', N'CS-MPPG-CIC-TPML', N'TPML', N'Dolvi', 5, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'9042', N'1268', N'CS-OXE&A', N'TPML', N'Dolvi', 30, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1811', N'1442', N'SL-CIVIL', N'Salav', N'Salav', 42, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1811', N'1443', N'SL-ELECTRICAL', N'Salav', N'Salav', 33, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1811', N'1444', N'SL-INSTRUMENTATI', N'Salav', N'Salav', 18, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1811', N'1445', N'SL-FIRE & SAFTY', N'Salav', N'Salav', 7, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1811', N'1448', N'SL-IR,ADMIN,T O', N'Salav', N'Salav', 7, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1811', N'1450', N'SL-MECHANICAL', N'Salav', N'Salav', 100, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1811', N'1451', N'SL-PROD OPRN', N'Salav', N'Salav', 18, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1811', N'1453', N'SL-QA & EC', N'Salav', N'Salav', 4, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1'),
        (N'1811', N'1456', N'SL-JETTY-MECH', N'Salav', N'Salav', 5, N'Confirmed', N'jsw-supply-department-master-2026-12-12-v1')
    ) AS source (plant_code,storage_location_code,storage_location_name,department,location_name,supply_pending_rows,reviewer_comments,master_version)
       ON target.plant_code=source.plant_code AND target.storage_location_code=source.storage_location_code
    WHEN MATCHED THEN UPDATE SET
        storage_location_name=source.storage_location_name,
        department=source.department,
        location_name=source.location_name,
        supply_pending_rows=source.supply_pending_rows,
        mapping_status=N'CONFIRMED',
        reviewer_comments=source.reviewer_comments,
        master_version=source.master_version
    WHEN NOT MATCHED BY TARGET THEN INSERT
        (plant_code,storage_location_code,storage_location_name,department,location_name,supply_pending_rows,mapping_status,reviewer_comments,master_version)
        VALUES(source.plant_code,source.storage_location_code,source.storage_location_name,source.department,source.location_name,source.supply_pending_rows,N'CONFIRMED',source.reviewer_comments,source.master_version);

    IF EXISTS (SELECT 1 FROM dbo.schema_migrations WHERE version=1
               AND (name<>N'baseline_existing_control_tower_schema' OR checksum<>N'8d3ea7070f023556e09f55ca0fb1ad0fa7a2c5dca4190d51b171076e89d6ee56'))
        THROW 51001, 'Schema migration v0001 already has a different checksum; stop and use the migration runner.', 1;
    IF NOT EXISTS (SELECT 1 FROM dbo.schema_migrations WHERE version=1)
        INSERT INTO dbo.schema_migrations(version,name,checksum,applied_at,duration_ms)
        VALUES(1,N'baseline_existing_control_tower_schema',N'8d3ea7070f023556e09f55ca0fb1ad0fa7a2c5dca4190d51b171076e89d6ee56',
               CONVERT(NVARCHAR(33), SYSUTCDATETIME(), 127),0);
    IF NOT EXISTS (SELECT 1 FROM dbo.schema_migrations WHERE version=2)
        INSERT INTO dbo.schema_migrations(version,name,checksum,applied_at,duration_ms)
        VALUES(2,N'add_supply_dashboard_composite_indexes',N'5374af873f32e0f0c452e723b5adda97bcee23022caac7ab651198b52bfca9ff',
               CONVERT(NVARCHAR(33), SYSUTCDATETIME(), 127),0);
    IF NOT EXISTS (SELECT 1 FROM dbo.schema_migrations WHERE version=3)
        INSERT INTO dbo.schema_migrations(version,name,checksum,applied_at,duration_ms)
        VALUES(3,N'fix_cs_hsm_inst_department_to_sms1',N'3fbd56a56a8d71349796418e448c564cfbd107729e0c391a24d8271ecb06db54',
               CONVERT(NVARCHAR(33), SYSUTCDATETIME(), 127),0);
    IF NOT EXISTS (SELECT 1 FROM dbo.schema_migrations WHERE version=4)
        INSERT INTO dbo.schema_migrations(version,name,checksum,applied_at,duration_ms)
        VALUES(4,N'drop_unused_nfa_denied_cases_table',N'22ce641aed07d15acc3f7dab4895ad66e6940c2fd9b743d95abbc473cdbc9c0c',
               CONVERT(NVARCHAR(33), SYSUTCDATETIME(), 127),0);
    IF NOT EXISTS (SELECT 1 FROM dbo.schema_migrations WHERE version=5)
        INSERT INTO dbo.schema_migrations(version,name,checksum,applied_at,duration_ms)
        VALUES(5,N'add_emergency_cases_table',N'47af04e226abcd45502b55678b93a7898645129294eac885a94296e50d646b6a',
               CONVERT(NVARCHAR(33), SYSUTCDATETIME(), 127),0);

    COMMIT TRANSACTION;
    PRINT N'JSW Control Tower finalized schema (v5) initialized in CPTControlTower.';
    PRINT N'Verify dbo.schema_migrations and the eleven application tables before starting the dashboard.';
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
