# SMARTPOULTRY Database Documentation

## Database Information

| Item | Details |
| --- | --- |
| Database Type | PostgreSQL when configured. SQLite is available for local development and automated tests. |
| Project | SMARTPOULTRY |
| Purpose | Stores user accounts, farm records, flock data, inventory, revenue, expenses, reports, predictions, notifications, and feedback. |

## Entity Relationship Diagram

This diagram shows the revised relationships. See the [full ERD](SMARTPOULTRY_ERD.svg) for the complete view. The [system UML](UML_DIAGRAM.md) includes the other modules.

```mermaid
erDiagram
    accounts_userprofile ||--|| accounts_accountdetails : has
    accounts_userprofile ||--o| core_farm : owns
    core_farm o|--o{ accounts_accountdetails : assigned_to
    core_farm ||--o{ core_branch : contains
    core_branch o|--o{ flocks_flock : houses
    flocks_flock ||--o{ production_healthrecord : has
    production_healthrecord o|--o| expenses_expense : generates
    production_healthrecord o|--o| expenses_expense : links_existing
    accounts_userprofile ||--o{ reports_report : saves
```

## Main Database Tables

| Table | Description |
| --- | --- |
| `accounts_userprofile` | Stores sign-in credentials and access state. |
| `accounts_accountdetails` | Stores profile and farm assignment details. |
| `core_branch` | Stores additional farm branches. |
| `core_farm` | Stores farm profile information. |
| `flocks_flock` | Stores poultry flock or batch records. |
| `inventory_inventory` | Stores feed, medicine, equipment, and supply inventory. |
| `revenue_revenue` | Stores farm income records. |
| `expenses_expense` | Stores farm cost records. |
| `reports_report` | Stores generated farm reports. |
| `analytics_prediction` | Stores prediction and forecast results. |
| `core_feedback` | Stores user feedback and admin responses. |
| `notifications_notification` | Stores user notifications. |
| `notifications_notificationpreference` | Stores notification preference settings. |
| `notifications_alert` | Stores automated farm alerts. |
| `production_productionrecord` | Stores daily production records. |
| `production_mortalityrecord` | Stores flock mortality records. |
| `production_healthrecord` | Stores flock health and vaccination records. |
| `production_breedinformation` | Stores poultry breed reference information. |
| `inventory_feedtype` | Stores feed type reference data. |
| `accounts_userrole` | Stores custom user role definitions. |

## Table Fields

### `accounts_userprofile`

Stores credentials and access state. Existing account IDs and password hashes are preserved during the migration.

| Field | Purpose |
| --- | --- |
| `id` | Primary key |
| `username` | Login username |
| `email` | Login and verification email address |
| `password` | Django password hash |
| `role` | Application role |
| `is_active`, `is_active_user` | Authentication and administrative account status |
| `is_staff`, `is_superuser` | Django administrative permissions |
| `email_verification_pending` | Registered account awaiting email confirmation |
| `email_verified_at` | Time the address was confirmed, if recorded |
| `last_login`, `date_joined`, `created_at`, `updated_at` | Account timestamps |

### `accounts_accountdetails`

| Field | Purpose |
| --- | --- |
| `account_id` | Primary key and one-to-one foreign key to the credential record |
| `first_name`, `last_name` | Name displayed in profile and account management |
| `phone` | Contact phone number |
| `farm_id` | Optional farm assignment |

### `core_farm`

Stores farm profile information.

| Field | Purpose |
| --- | --- |
| `id` | Primary key |
| `owner_id` | Linked user account that owns the farm |
| `name` | Farm name |
| `location`, `address` | Legacy location values retained for existing records |
| `city`, `province`, `barangay`, `sitio` | Individual address components. Sitio also holds a barrio name. |
| `established_date` | Date the farm was established |
| `contact_email` | Farm contact email |
| `contact_phone` | Farm contact phone |

### `core_branch`

| Field | Purpose |
| --- | --- |
| `id`, `farm_id` | Branch primary key and parent farm |
| `name`, `status` | Branch name and active or inactive state |
| `city`, `province`, `barangay`, `sitio` | Individual address components |
| `address` | Original address text retained for branches created before the migration |
| `contact_number`, `description` | Branch contact and optional notes |
| `created_at`, `updated_at` | Branch timestamps |

### `production_healthrecord`

| Field | Purpose |
| --- | --- |
| `id`, `flock_id`, `date` | Health record primary key, flock, and observation date |
| `health_status`, `disease_name` | Flock health status and disease name when applicable |
| `vaccination_name`, `medication`, `treatment`, `notes` | Recorded care |
| `affected_birds` | Positive count for a new disease record. Older records can retain an unknown count. |
| `existing_expense_id` | Optional unique reference to an existing medicine expense for the same owner and branch. Deleting a health record preserves this expense. |
| `medicine_cost` | Separate medicine purchase cost. A positive cost creates one expense and cannot be combined with an existing expense link. |

### `flocks_flock`

Stores poultry flock records.

| Field | Purpose |
| --- | --- |
| `id` | Primary key |
| `flock_id` | Flock identifier shown in the system |
| `breed` | Poultry breed or type |
| `quantity` | Number of birds in the flock |
| `status` | Flock status such as active, sold, deceased, or retired |
| `date_added` | Date the flock was added |
| `expected_production_date` | Expected production date |
| `notes` | Additional flock notes |

### `inventory_inventory`

Stores farm inventory items.

| Field | Purpose |
| --- | --- |
| `id` | Primary key |
| `item_type` | Item category such as feed, medicine, equipment, or other |
| `name` | Inventory item name |
| `quantity` | Available quantity |
| `unit` | Measurement unit |
| `cost_per_unit` | Cost per unit |
| `total_value` | Total inventory value |
| `date_added` | Date the item was added |
| `last_updated` | Date the item was last updated |
| `notes` | Additional notes |

### `revenue_revenue`

Stores farm income records.

| Field | Purpose |
| --- | --- |
| `id` | Primary key |
| `flock_id` | Related flock, if applicable |
| `revenue_type` | Income category such as eggs, meat, birds, manure, or other |
| `quantity` | Quantity sold or recorded |
| `unit` | Unit of measurement |
| `price_per_unit` | Selling price per unit |
| `total_amount` | Total income amount |
| `date` | Revenue date |
| `notes` | Additional notes |

### `expenses_expense`

Stores farm expense records.

| Field | Purpose |
| --- | --- |
| `id` | Primary key |
| `expense_type` | Expense category such as feed, medicine, equipment, labor, utilities, or maintenance |
| `description` | Expense description |
| `amount` | Expense amount |
| `date` | Expense date |
| `category` | Additional category label |
| `health_record_id` | Optional unique link to the health record that created the medicine expense |
| `notes` | Additional notes |

### `reports_report`

Stores generated reports.

| Field | Purpose |
| --- | --- |
| `id` | Primary key |
| `report_type` | Report type such as daily, weekly, monthly, production, or financial |
| `title` | Report title |
| `start_date` | Report start date |
| `end_date` | Report end date |
| `summary` | Report summary |
| `generated_at` | Date and time the report was generated |

### `analytics_prediction`

Stores prediction and forecast records.

| Field | Purpose |
| --- | --- |
| `id` | Primary key |
| `prediction_type` | Prediction category such as eggs, meat, profit, or expenses |
| `forecast_date` | Forecast date |
| `predicted_value` | Predicted value |
| `actual_value` | Actual value, if available |
| `accuracy_percentage` | Prediction accuracy |
| `method` | Prediction method used |

### `core_feedback`

Stores user feedback.

| Field | Purpose |
| --- | --- |
| `id` | Primary key |
| `user_id` | User who submitted the feedback |
| `subject` | Feedback subject |
| `message` | Feedback message |
| `rating` | User rating |
| `status` | Feedback status |
| `admin_response` | Admin response |

## Main Relationships

| Relationship | Description |
| --- | --- |
| `UserProfile` to `Farm` | A user can own one farm. |
| `AccountDetails` to `Farm` | A profile may be assigned to a farm. |
| `UserProfile` to `Feedback` | A user can submit feedback. |
| `UserProfile` to `Notification` | A user can receive notifications. |
| `UserProfile` to `NotificationPreference` | A user has notification settings. |
| `Farm` to `Alert` | A farm can have automated alerts. |
| `Flock` to `Revenue` | A flock can be connected to income records. |
| `Flock` to `ProductionRecord` | A flock can have production records. |
| `Flock` to `MortalityRecord` | A flock can have mortality records. |
| `Flock` to `HealthRecord` | A flock can have health records. |

## Current Sample Records

### Flocks

| Flock ID | Breed | Quantity | Status |
| --- | --- | ---: | --- |
| `1` | layers | 13 | active |
| `2` | broilers | 12 | active |

### Inventory

| Item | Type | Quantity | Unit | Cost Per Unit | Total Value |
| --- | --- | ---: | --- | ---: | ---: |
| Chick Booster | feed | 10 | 10kg | 50 | 500 |

### Revenue

| Type | Quantity | Price Per Unit | Total Amount | Date |
| --- | ---: | ---: | ---: | --- |
| eggs | 90 | 10 | 900 | 2026-06-30 |

### Expenses

| Type | Description | Amount | Date |
| --- | --- | ---: | --- |
| feed | Chick Booster | 500 | 2026-06-30 |

### Feedback

| Subject | Message | Rating | Status |
| --- | --- | ---: | --- |
| An Excellent Job | Wonderful website | 5 | new |

## Email verification configuration

New public registrations require email verification before sign-in. Configure a working outbound mail backend and `DEFAULT_FROM_EMAIL`. For the Resend backend, set `RESEND_API_KEY` and use a sender authorized by that provider. Accounts created before this migration retain their current access. Links expire after 48 hours and can be requested again from Login.

## Defense revision migration notes

1. Back up the target PostgreSQL database and confirm it can be restored. Validate the migration on a restored copy before upgrading production.
2. Core migration 0018 adds the four address columns to farms and branches. It retains original address and location text. The Farm page flags missing province, city or municipality, or barangay. The owner can fill those fields without having to guess the contents of an old address. Barrio or sitio is optional.
3. Accounts migrations 0003 through 0005 create the profile table, backfill it by existing account ID, and remove the duplicate profile fields from the credentials table. Existing roles, authentication flags, password hashes, and account IDs retain their values.
4. Production 0008 and 0009 and Expenses 0008 add the medicine cost, affected-bird count, and medicine expense relationships. Existing health, expense, and production records retain their original values. Historical unknown affected counts remain empty. A manually linked expense remains in the ledger when the health record is removed. An expense created from the health record follows that record.
5. Apply migrations using `python smartpoultry/manage.py migrate`. Verify migrated sign-in and roles, legacy address completion, financial totals, and both PDF report periods. Configure and check outbound email before deploying the mandatory verification workflow. Rehearse rollback on a copy and retain a backup for any schema rollback after new records are created.
