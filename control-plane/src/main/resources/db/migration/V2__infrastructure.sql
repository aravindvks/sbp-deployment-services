-- Step 6: infrastructure plans are requested and audited per cluster (a cluster can hold several environments).
alter table release_request add column cluster varchar(64);
alter table release_request alter column environment drop not null;
alter table audit_event add column cluster varchar(64);
