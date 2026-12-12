---
title: "Create a Microsoft Fabric connection"
source_url: https://help.qlik.com/en-US/cloud-services/Subsystems/ODBC_Connector_help/Content/Connectors_ODBC/MS-Fabric/Create-MS-Fabric-connection.htm
guide: "Qlik Cloud"
product: "Qlik Cloud"
version: ""
last_updated: "2026-12-11"
breadcrumbs: ["Qlik Cloud", "Analyzing data", "Loading and modeling analytics data", "Loading analytics data", "Data sources in Qlik Cloud Analytics", "ODBC databases", "Microsoft Fabric"]
---

# Create a Microsoft Fabric connection

To access data stored in a Fabric Warehouse or a Fabric SQL database, you need the server name, the database name, and a Microsoft Entra ID service principal with access to the Microsoft Fabric workspace. After you create a connection to Microsoft Fabric, you can select data from the available tables and load that data into your application.

In Qlik Sense and Qlik Cloud Analytics Services, you connect to Microsoft Fabric through the Add data dialog or the Data load editor.

## Before you start

To work with data connections, your tenant administrator needs to assign you the required permissions for Data connections. For more information, see [Assigning permissions for users to work with data connections](/en-US/cloud-services/Subsystems/Hub/Content/Sense_Hub/Admin/mc-administer-data-connections.htm#Permissions).

## Setting up service principal access in Microsoft Fabric

The connector authenticates with a service principal. Set up the service principal and give it access to your Microsoft Fabric workspace before you create the connection. These steps require administrator permissions in Microsoft Entra ID and Microsoft Fabric.

Do the following:

1. In Microsoft Entra ID, register an application and create a client secret for it.

   Make a note of the Application (client) ID and the client secret value. You need them when you create the connection.

   For more information, see [Quickstart: Register an application with the Microsoft identity platform](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app).
2. In Microsoft Fabric, go to OneLake catalog > Govern > Configurations > Tenant settings and turn on Service principals can call Fabric public APIs.

   This step requires the Fabric administrator role. If the setting applies only to specific security groups, add the service principal to one of these groups.

   For more information, see [Developer admin settings](https://learn.microsoft.com/en-us/fabric/admin/service-admin-portal-developer).
3. In the Microsoft Fabric workspace that contains your Warehouse or SQL database, click Manage access > Add people or groups.
4. Add the service principal and assign it a workspace role that gives access to the Warehouse or SQL database.

   For more information, see [Give users access to workspaces](https://learn.microsoft.com/en-us/fabric/fundamentals/give-access-workspaces).

## Setting up the database properties

Database properties that can be configured

| Database property | Description | Required |
| --- | --- | --- |
| Server | Server name of the Fabric Warehouse or Fabric SQL database. You can find the server name in the SQL connection string of the item in Microsoft Fabric.  The connector connects to the server on port 1433. | Yes |
| Database | Name of the Fabric Warehouse or Fabric SQL database. | Yes |

## Authenticating the driver

The connector authenticates with a Microsoft Entra ID service principal. Other authentication methods are not supported.

Authentication properties that can be configured

| Authentication property | Description | Required |
| --- | --- | --- |
| Authentication Mechanism | Select Azure Service Principal. | Yes |
| Client ID | Application (client) ID of the service principal. | Yes |
| Client Secret | Client secret value of the service principal. | Yes |

## Account properties

### Credentials

Credentials are used to prove that a user is allowed to access the data in a connection.

There are two types of credentials that can be used when making a connection in Qlik Cloud. If you leave the User defined credentials check box deselected, then only one set of credentials will be used for the connection. These credentials belong to the connection and will be used by anyone who can access it. For example, if the connection is in a shared space, every user in the space will be able to use these credentials. This one-to-one mapping is the default setting.

If you select User defined credentials, then every user who wants to access this connection will need to input their own credentials before selecting tables or loading data. These credentials belong to a user, not a connection. User defined credentials can be saved and used in multiple connections of the same connector type.

In the Data load editor, you can click the ![Primary key](../_images/en-US/cloud-services/Subsystems/ODBC_Connector_help/Content/Resources/Images/Icons/ic_key.svg) underneath the connection to edit your credentials. In spaces or Data manager, you can edit credentials by right-clicking on the connection and selecting Edit Credentials.

See which authentication type applies on each connector's page.

Account properties

| Account property | Description |
| --- | --- |
| User defined credentials | Select this check box if you want users that access this connection to have to input their own credentials. Deselect this check box if credentials can be shared with anyone who has access to this connection. |
| New credentials | Drop-down menu item that appears if User defined credentials is selected. |
| Existing credentials | Drop-down menu item that appears if User defined credentials is selected. |
| User | User name for the connection. |
| Password | Password for the connection. |
| Credentials name | Name given to a set of user defined credentials. |

## Load optimization

Load properties that can be configured

| Property | Description | Required |
| --- | --- | --- |
| Max String Length | Maximum length of string fields. This can be set from 256 to 16384 characters. The default value is 4096. Setting this value close to the maximum length may improve load times, as it limits the need to allocate unnecessary resources. If a string is longer than the set value, it will be truncated, and the exceeding characters will not be loaded. | No |

Information note

To load columns with the Time or DateTimeOffset data type, select Use Bulk Reader. If Use Bulk Reader is not selected, loading data that contains these columns fails.

## Advanced options

Information noteThis section is for advanced users who want to add their own custom connection parameters that are not displayed above.

Advanced options

| Property | Description | Required |
| --- | --- | --- |
| Name | Name of the custom property. You can add additional properties by clicking the Plus sign icon. | No |
| Value | Value of the property. | No |

Information noteWhen you connect to Microsoft Fabric with the Data load editor dialog, Test Connection enables you to test the connection before you attempt to create it.
