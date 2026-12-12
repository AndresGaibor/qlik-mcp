---
title: "Microsoft Fabric"
source_url: https://help.qlik.com/en-US/cloud-services/Subsystems/ODBC_Connector_help/Content/Connectors_ODBC/MS-Fabric/MS-Fabric-connector.htm
guide: "Qlik Cloud"
product: "Qlik Cloud"
version: ""
last_updated: "2026-12-11"
breadcrumbs: ["Qlik Cloud", "Analyzing data", "Loading and modeling analytics data", "Loading analytics data", "Data sources in Qlik Cloud Analytics", "ODBC databases"]
---

# Microsoft Fabric

Connect to Microsoft Fabric to load data from a Fabric Warehouse or a Fabric SQL database into an application. You create the connection by selecting Microsoft Fabric from the list of connectors in the Add data or Data load editor dialogs.

The connector authenticates to Microsoft Fabric with a Microsoft Entra ID service principal.

Information noteIndustry-accepted best practices must be followed when using or allowing access through the ODBC Connector. Administrators must follow The Principle of Least Privilege when setting up source database privileges and permissions.

## Supported Microsoft Fabric items

You can load data from the following Microsoft Fabric items:

- Fabric Warehouse
- Fabric SQL database

## Supported Microsoft Fabric data types

The following data types are supported by the Microsoft Fabric connector. A Fabric Warehouse supports only a subset of these data types. For the data types available in a Fabric Warehouse, see [Data types in Fabric Data Warehouse](https://learn.microsoft.com/en-us/fabric/data-warehouse/data-types).

- BigInt
- Binary
- Bit
- Char
- Date
- DateTime
- DateTime2
- DateTimeOffset
- Decimal
- Float
- Image
- Int
- Money
- NChar
- NText
- Numeric
- NVarChar
- NVarChar(max)
- Real
- SmallDateTime
- SmallInt
- SmallMoney
- SysName
- Text
- Time
- TinyInt
- UniqueIdentifier
- VarBinary
- VarBinary(max)
- VarChar
- VarChar(max)
- XML

Information noteTo load columns with the Time or DateTimeOffset data type, select Use Bulk Reader in the connection properties. For more information, see [*Create a Microsoft Fabric connection*](Create-MS-Fabric-connection.htm).

The following data types are not supported:

- Cursor
- Geography
- Geometry
- HierarchyID
- SQL\_Variant
