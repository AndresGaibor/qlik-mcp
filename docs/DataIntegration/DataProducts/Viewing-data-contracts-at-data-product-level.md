---
title: "Viewing data contracts at the data product level"
source_url: https://help.qlik.com/en-US/cloud-services/Subsystems/Hub/Content/Sense_Hub/DataIntegration/DataProducts/Viewing-data-contracts-at-data-product-level.htm
guide: "Qlik Cloud"
product: "Qlik Cloud"
version: ""
last_updated: "2026-12-11"
breadcrumbs: ["Qlik Cloud", "Integrating data", "Working with data products"]
---

# Viewing data contracts at the data product level

Data contracts are defined and evaluated at the dataset level. When datasets are grouped into a data product, you can now see a consolidated view of the data contracts directly from the data product, so you do not need to open each dataset individually to check its contract status.

Information noteYou need one of the following subscriptions:

- Qlik Talend Cloud Enterprise
- Qlik Talend Cloud Premium
- Qlik Cloud Analytics Premium
- Qlik Cloud Analytics Enterprise
- Qlik Sense Enterprise SaaS

![Data contract summary on the data product overview page](../../_images/en-US/cloud-services/Subsystems/Hub/Content/Resources/Images/data-product-data-contract-overview.png)

## What you can see at the data product level

From the data product Overview tab, the dataset table includes a Data contract column for each dataset. If all activated expectations pass, the status is Passed. If at least one expectation warns or fails, the status shows the number of warnings or failures and the total number of activated expectations.

- Passed means that all activated expectations passed.
- A warning status shows the number of warnings out of the total activated expectations.
- A fail status shows the number of failures out of the total activated expectations.
- Deactivated means that the dataset has no activated expectation.

The Data contract column is available only to users with permission to read data quality information.

For more information about data contracts, expectations, and how they are evaluated at the dataset level, see [*Managing data contracts*](Managing-data-contracts.htm).

## Viewing data contract status in the Data quality tab

From the Data quality tab, each trust score dimension shows the number of failed or warned data contract expectations that are linked to it. Failures take priority over warnings. If all expectations pass, or if the data contract has no activated expectations, no status is shown for the dimension.

The side panel shows the overall contract status for each dataset as Pass, Warn, or Fail, together with a percentage. A dataset without a data contract shows No data contract.

## Viewing data contract status in data product documentation

When you document a data product, each dataset section includes data contract information. The section shows the number of activated expectations, and the number of passing and failing expectations. For more information about generating data product documentation, see [*Documenting a data product*](Documenting-data-product.htm).
