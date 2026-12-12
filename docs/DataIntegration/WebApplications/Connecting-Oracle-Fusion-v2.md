---
title: "Oracle Fusion"
source_url: https://help.qlik.com/en-US/cloud-services/Subsystems/Hub/Content/Sense_Hub/DataIntegration/WebApplications/Connecting-Oracle-Fusion-v2.htm
guide: "Qlik Cloud"
product: "Qlik Cloud"
version: ""
last_updated: "2026-12-11"
breadcrumbs: ["Qlik Cloud", "Integrating data", "Setting up spaces and connections", "Setting up connections to data sources", "Connecting to SaaS applications", "Supported SaaS applications"]
---

# Oracle Fusion

Use the Oracle Fusion connector to replicate the Public View Objects (PVOs) exposed by Business Intelligence Cloud Connector (BICC).

The extract flow uses BICC, Oracle Enterprise Scheduler Service (ESS), and Oracle Universal Content Management (UCM). For more information, see [Overview of Business Intelligence Cloud Connector](https://docs.oracle.com/en/cloud/saas/applications-common/26c/biacc/overview-of-business-intelligence-cloud-connector.html) in the Oracle documentation.

BICC does not serve rows over an API. For each selected table, the connector creates or reuses a BICC extract job, submits it to ESS, and waits for the job to finish. It then locates the output file in UCM, downloads and unzips the file, and delivers the rows to your destination.

This preview release supports HTTP Basic authentication with a username and password. OAuth authentication is planned for a later release and is not currently supported. If the password changes or expires, tasks using the connection fail until you update the password in the connection.

## Preparing for authentication

To access your data, you need to authenticate the connection with your account credentials.

Information noteMake sure that the account you use has read access to the tables you want to fetch.

Before you create a connection, make sure that you have:

- An Oracle Cloud account with an active Oracle Fusion subscription and access to the Oracle application console.
- The Service Environment URL for your instance.
- A Security Manager role, or an administrator who has that role, to complete the security console procedures.
- A dedicated integration user with the BICC and UCM roles described below. Do not use a personal account.
- UCM external storage configured for BICC. BICC writes extract files there, and the connector reads them from that storage.
- At least one supported application family: Customer Experience (CX), Enterprise Resource Planning (ERP), Supply Chain Management (SCM), or Human Capital Management (HCM).

To find the Service Environment URL:

1. Log into your [Oracle Fusion Cloud](https://www.oracle.com/cloud/sign-in.html) account.
2. Open Active Applications and click your Oracle application instance.
3. Copy the Service Environment URL.

To create an Oracle Fusion user:

1. Log into your [Oracle Fusion Cloud](https://www.oracle.com/cloud/sign-in.html) account.
2. Navigate to Tools > Security Console > Users > Add User Account.
3. Complete the User information section.
4. Record the username and password for the connection.
5. Click Save and Close.

To create the BICC and UCM roles:

1. Log into your [Oracle Fusion Cloud](https://www.oracle.com/cloud/sign-in.html) account.
2. Navigate to Tools > Security Console > Roles.
3. Click Create Role. Create the BICC and UCM roles with these values:
   - Role Name: `BICC_QLIK_ROLE` and `UCM_QLIK_ROLE`.
   - Role Code: `BICC_ADMIN_QLIK` and `UCM_ADMIN_QLIK`.
   - Role Category: `BI - Abstract Role`.
   - Predefined: clear this checkbox.
4. Add these parent roles:
   - `ESS Administration Role`
   - `ORA_ASM_APPLICATION_IMPLEMENTATION_ADMIN_ABSTRACT`
   - `OBIA_EXTRACTTRANSFORMLOAD_RWD`
5. Add the integration user to the role.
6. Click Save and Close.

The account also needs read access to the business data that you want to replicate. Grant this access through Oracle data-security policies. The BICC and ESS roles do not grant access to the underlying rows.

To configure UCM storage for BICC:

1. Open BI Applications Configuration Manager at `https://<service-environment-url>/biacm`.
2. Sign in.
3. Click Configure External Storage.
4. Select the UCM Connections tab and click Test UCM Connection.
5. After the connection succeeds, click OK.

UCM extract files use the naming pattern `file_datastore-name_schedule-id_timestamp`.

### Optional BICC settings

To add a custom object to an offering:

Tables that are not part of an offering are not available to the connector. To make a custom object available, follow [Add a Datastore for an Offering](https://docs.oracle.com/en/cloud/saas/applications-common/26d/biacc/add-a-data-store-for-an-offering.html) in the Oracle documentation.

To set primary keys for custom objects:

Custom objects without a defined key are replicated without a primary key.

1. Open BI Applications Configuration Manager at `https://<service-environment-url>/biacm` and sign in.
2. Click Manage Offerings and Data Stores.
3. Open the offering associated with the custom objects.
4. Select the custom datastore and open Edit Columns.
5. Select the checkbox for each key column in the Primary Key column.
6. Click Save.

## Creating the connection

For more information, see [*Connecting to SaaS applications*](../Landing/connecting-web-applications.htm).

1. Fill in the required connection properties.
2. Provide a name for the connection in Connection name.
3. Select Open connection metadata to define metadata for the connection when it has been created.
4. Click Create.

Enter the following connection settings. The username and password are for the dedicated Oracle Fusion integration user.

Connection settings

| Setting | Description |
| --- | --- |
| Data gateway | Select a Data Movement gateway if required by your use case.  Information note This field is not available with the Qlik Talend Cloud Starter subscription, as it does not support Data Movement gateway. If you have another subscription tier and do not want to use Data Movement gateway, select None.  For information on the benefits of Data Movement gateway and use cases that require it, see [*Qlik Data Gateway - Data Movement*](../../Gateways/replication-gateway.htm). |
| Start Date | Historical replication start date, in `YYYY-MM-DDT00:00:00Z` format. For example, `2024-01-01T00:00:00Z`. |
| Base URL | The Service Environment URL for your Oracle Fusion instance. Enter the base URL without a path. |
| Username | Username. |
| Password | Password. |
| Discovery Parents | Restricts discovery to the listed top-level BICC application modules. Values are the first segment of a datastore name, for example `FscmTopModelAM` for ERP and SCM, `CrmAnalyticsAM` for CX, or `HcmTopModelAnalyticsGlobalAM` for HCM. Leave empty to offer every module. |
| Datastores | Restricts discovery to the listed BICC datastore names, for example `FscmTopModelAM.FinApInvTransactionsAM.InvoiceHeaderPVO`. Leave empty to offer all datastores allowed by the other filters. This setting applies together with Discovery Parents. |
| Discovery Limit | Caps the number of tables offered for selection. The limit is applied after Discovery Parents and Datastores. |

## Tables replicated

### Select data to replicate

The connector discovers datastores from the BICC catalog when you create a connection. Depending on your Oracle Fusion configuration, BICC can expose datastores for Customer Experience, Enterprise Resource Planning, Supply Chain Management, and Human Capital Management. Available tables depend on the applications provisioned in your instance, enabled BICC offerings, and the integration user's access. The connector does not use a fixed schema.

Table names are based on BICC datastore names. The connector converts names to lowercase and replaces each run of non-alphanumeric characters with one underscore. For example, `FscmTopModelAM.FinApInvTransactionsAM.InvoiceHeaderPVO` becomes `fscmtopmodelam_finapinvtransactionsam_invoiceheaderpvo`.

Column metadata comes from BICC. Custom attributes registered in BICC are included the next time the connection reads metadata. BICC metadata identifies key columns, but a datastore without a key column is still offered without a primary key.

The BICC catalog can contain several thousand datastores across the supported application families. A connection can offer roughly 300 tables in practice, but the limit varies with Oracle response speed.

Start with a narrow connection and create several connections for different subject areas rather than one broad connection. If connection creation fails, reduce the scope and create the connection again. Selecting Refresh on the failed connection does not recover it.

### Understand replication

Replication behavior depends on the metadata for each datastore:

- If BICC identifies a last-update date, the connector uses it as the replication key for incremental replication.
- If BICC does not identify a last-update date but identifies a creation date, the connector uses the creation date.
- If BICC identifies neither date, the connector uses full-table replication.

The first extract for a BICC job includes available history. After each successful extract, Oracle advances the job's extract watermark, and later extracts return changes since that watermark. Resetting a replication task does not reset the Oracle watermark. To extract a table from scratch, reset or recreate its BICC extract job in the BICC console.

Every column is nullable. Empty values in an extract file are replicated as null.

#### Replicated data types

BICC data types and replicated types

| BICC attribute type | Replicated type |
| --- | --- |
| `string`, `varchar`, `char`, `uuid` | string |
| `integer`, `int`, `long`, `short` | integer |
| `number`, `numeric`, `double`, `decimal`, `float` | number |
| `boolean`, `bool` | boolean |
| `date`, `datetime`, `timestamp`, `time`, `offsetdatetime` | string with date-time format |
| `array`, `list` | array |
| `object`, `record`, `map` | object |
| Other types | string |

Key columns that BICC types as a general `number` are replicated as integers because BICC key columns hold identifiers.

## Limitations and considerations

- **MySQL is not supported as a target.** BICC datastore names can produce table or column identifiers longer than MySQL's 64-character limit. Most generated names exceed that limit.
- **Use dedicated UCM storage.** Although extract files have unique names, the connector selects a file by datastore name and recency. Another BICC consumer using the same storage can cause the connector to select that consumer's file.
- **Some declared key columns can contain null values.** BICC marks key columns in datastore metadata, but does not guarantee that every row has a value in those columns.
