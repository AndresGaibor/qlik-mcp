---
title: "Creating a tenant from a subscription"
source_url: https://help.qlik.com/en-US/cloud-services/Subsystems/Hub/Content/Sense_Hub/Admin/create-tenant-from-subscription.htm
guide: "Qlik Cloud"
product: "Qlik Cloud"
version: ""
last_updated: "2026-12-11"
breadcrumbs: ["Qlik Cloud", "Deploying and administering Qlik Cloud", "Administering Qlik Cloud", "Managing your Qlik Cloud subscription"]
---

# Creating a tenant from a subscription

Create a new tenant from an existing subscription, for example, when managing multiple tenants in an OEM scenario.

## Creating a tenant

Before you begin:

- You must be the service account owner (SAO).
- The subscription status must be Active or Trial active, and the subscription must allow tenant creation.

Do the following:

1. Sign in to My Qlik as the SAO.
2. Click List all my tenants, then select Subscriptions in the navigation pane.
3. Open the subscription you want to use, then click Create tenant.
4. In the Subscription and region step, the subscription you opened is selected by default. Change it if needed, then select a region for the new tenant.
5. Click Create tenant to submit the request.

When creation succeeds, the tenant is assigned its own tenant ID, and the wizard opens the Tenant details step.

## After you create the tenant

The tenant is activated in the background. You can check its status on the Tenant details page or the Tenant list page. To open the tenant, click the tenant hostname link on the Tenant details page.

For more information about tenant creation and configuration, see [*Creating and configuring your tenant*](../Introduction/qcs-tenant-domain.htm).

## Troubleshooting

If tenant creation fails, review the error details, code, and trace ID in the error dialog. Use Copy to clipboard to include the details in a support request.
