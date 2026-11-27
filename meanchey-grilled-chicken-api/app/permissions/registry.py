"""Single source of truth for permissions and the feature access levels built on them.

Adding a feature:
  1. Add its module to MODULES and its permissions to PERMISSIONS below.
  2. Add a FeatureDef to FEATURES so the general manager (for the GM itself: the superadmin)
     can set it (Off / View only / [Record /] Full access) on the Access tab. Detailed
     permissions are managed by the superadmin only.
  3. Optionally add defaults to DEFAULT_PERMISSIONS. Defaults for a newly added permission are
     also backfilled once to existing active users of those roles (see permissions/sync.py).
  4. Guard the endpoints with `require_permission("<code>")`.
The registry is synced into the `permissions` table on startup, so no migration is needed.
Removing an entry marks the permission inactive; it is never deleted.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from app.models.enums import Role


@dataclass(frozen=True)
class ModuleDef:
    code: str
    name_en: str
    name_km: str


@dataclass(frozen=True)
class PermissionDef:
    code: str
    module: str
    name_en: str
    name_km: str
    description_en: str
    description_km: str
    # Roles that may ever receive this permission. Superadmin implicitly holds everything.
    assignable_to: tuple[Role, ...]
    # Optional restriction: for a target role, the only grantor roles that may grant or revoke
    # this permission. Target roles not listed follow the normal hierarchy rules.
    grantable_by: Mapping[Role, tuple[Role, ...]] | None = None


MODULES: list[ModuleDef] = [
    ModuleDef("users", "User management", "គ្រប់គ្រងអ្នកប្រើប្រាស់"),
    ModuleDef("partners", "Partners", "ដៃគូ"),
    ModuleDef("production", "Production", "ផលិតកម្ម"),
    ModuleDef("production_plan", "Packaging plan", "ផែនការវេចខ្ចប់"),
    ModuleDef("inventory", "Inventory", "ស្តុក"),
    ModuleDef("orders", "Orders", "ការបញ្ជាទិញ"),
    ModuleDef("preparation", "Preparation", "ការរៀបចំ"),
    ModuleDef("attendance", "Attendance", "វត្តមាន"),
    ModuleDef("settings", "Settings", "ការកំណត់"),
]

_MANAGERS = (Role.GENERAL_MANAGER, Role.SUPERVISOR)
_GM_ONLY = (Role.GENERAL_MANAGER,)
_EVERYONE = (Role.GENERAL_MANAGER, Role.SUPERVISOR, Role.STAFF)

PERMISSIONS: list[PermissionDef] = [
    PermissionDef(
        code="users.view",
        module="users",
        name_en="View users",
        name_km="មើលអ្នកប្រើប្រាស់",
        description_en="View users within your scope.",
        description_km="មើលអ្នកប្រើប្រាស់ក្នុងដែនគ្រប់គ្រងរបស់អ្នក។",
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="users.create",
        module="users",
        name_en="Create users",
        name_km="បង្កើតអ្នកប្រើប្រាស់",
        description_en="Create users within your scope.",
        description_km="បង្កើតអ្នកប្រើប្រាស់ក្នុងដែនគ្រប់គ្រងរបស់អ្នក។",
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="users.update",
        module="users",
        name_en="Edit users",
        name_km="កែប្រែអ្នកប្រើប្រាស់",
        description_en="Edit users within your scope.",
        description_km="កែប្រែព័ត៌មានអ្នកប្រើប្រាស់ក្នុងដែនគ្រប់គ្រងរបស់អ្នក។",
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="users.delete",
        module="users",
        name_en="Deactivate users",
        name_km="បិទ/បើកគណនីអ្នកប្រើប្រាស់",
        description_en="Deactivate or reactivate users within your scope.",
        description_km="បិទ ឬបើកគណនីអ្នកប្រើប្រាស់ក្នុងដែនគ្រប់គ្រងរបស់អ្នកឡើងវិញ។",
        # Deactivating people is reserved for the general manager (and the superadmin).
        assignable_to=_GM_ONLY,
    ),
    PermissionDef(
        code="users.reset_password",
        module="users",
        name_en="Reset passwords",
        name_km="កំណត់ពាក្យសម្ងាត់ឡើងវិញ",
        description_en=(
            "Reset the password of users within your scope, or your own, to the Telegram username."
        ),
        description_km=("កំណត់ពាក្យសម្ងាត់របស់អ្នកប្រើប្រាស់ក្នុងដែនគ្រប់គ្រង ឬរបស់ខ្លួនឯង ទៅជាឈ្មោះ Telegram វិញ។"),
        # Only the general manager (and the superadmin, implicitly) may reset passwords.
        assignable_to=(Role.GENERAL_MANAGER,),
    ),
    PermissionDef(
        code="permissions.grant",
        module="users",
        name_en="Grant permissions",
        name_km="ផ្តល់សិទ្ធិ",
        description_en="Grant or revoke permissions you hold to users within your scope.",
        description_km="ផ្តល់ ឬដកសិទ្ធិដែលអ្នកមាន ទៅអ្នកប្រើប្រាស់ក្នុងដែនគ្រប់គ្រងរបស់អ្នក។",
        # Lets the general manager set feature access levels; supervisors never grant.
        assignable_to=_GM_ONLY,
    ),
    PermissionDef(
        code="users.manage_access",
        module="users",
        name_en="Manage staff access",
        name_km="គ្រប់គ្រងសិទ្ធិបុគ្គលិក",
        description_en=(
            "Set the feature access levels of staff within your scope, up to your own access."
        ),
        description_km=("កំណត់កម្រិតសិទ្ធិប្រើប្រាស់មុខងាររបស់បុគ្គលិកក្នុងដែនគ្រប់គ្រងរបស់អ្នក មិនលើសសិទ្ធិរបស់អ្នកឡើយ។"),
        # A supervisor's own grantor permission. Not permissions.grant: its stale rows on old
        # supervisors would silently become effective again.
        assignable_to=(Role.SUPERVISOR,),
    ),
]


def _partner_permissions(
    entity: str, name_en: str, name_km: str, plural_en: str
) -> list[PermissionDef]:
    """view / create / update / delete for a partner list (suppliers, customers)."""
    specs = [
        (
            "view",
            f"View {plural_en}",
            f"មើល{name_km}",
            f"See the {name_en} list, contact details and figures.",
            f"មើលបញ្ជី{name_km} ព័ត៌មានទំនាក់ទំនង និងតួលេខសង្ខេប។",
        ),
        (
            "create",
            f"Add {plural_en}",
            f"បន្ថែម{name_km}",
            f"Add new {plural_en} with name, location and phone.",
            f"បញ្ចូល{name_km}ថ្មី ដោយមានឈ្មោះ ទីតាំង និងលេខទូរស័ព្ទ។",
        ),
        (
            "update",
            f"Edit {plural_en}",
            f"កែប្រែ{name_km}",
            f"Change the name, location or phone of {plural_en}.",
            f"កែឈ្មោះ ទីតាំង ឬលេខទូរស័ព្ទរបស់{name_km}។",
        ),
        (
            "delete",
            f"Deactivate {plural_en}",
            f"បិទដំណើរការ{name_km}",
            f"Deactivate {plural_en} you no longer work with, or bring them back.",
            f"បិទ{name_km}ដែលលែងធ្វើការជាមួយ ឬបើកឱ្យដំណើរការឡើងវិញ។",
        ),
    ]
    return [
        PermissionDef(
            code=f"{entity}.{action}",
            module="partners",
            name_en=p_en,
            name_km=p_km,
            description_en=d_en,
            description_km=d_km,
            assignable_to=_EVERYONE,
        )
        for action, p_en, p_km, d_en, d_km in specs
    ]


PERMISSIONS += [
    *_partner_permissions("suppliers", "supplier", "អ្នកផ្គត់ផ្គង់", "suppliers"),
    *_partner_permissions("customers", "customer", "អតិថិជន", "customers"),
]

_PARTNER_CODES = frozenset(p.code for p in PERMISSIONS if p.module == "partners")

PERMISSIONS += [
    PermissionDef(
        code="production.view",
        module="production",
        name_en="View production",
        name_km="មើលផលិតកម្ម",
        description_en="See production batches, their steps and figures.",
        description_km="មើលបាច់ផលិតកម្ម ជំហាននីមួយៗ និងតួលេខសង្ខេប។",
        assignable_to=_EVERYONE,
    ),
    PermissionDef(
        code="production.create",
        module="production",
        name_en="Record production",
        name_km="កត់ត្រាផលិតកម្ម",
        description_en="Start batches, fill in their steps and finish them.",
        description_km="ចាប់ផ្តើមបាច់ថ្មី បំពេញជំហាននីមួយៗ និងបញ្ចប់ជំហាន។",
        assignable_to=_EVERYONE,
    ),
    PermissionDef(
        code="production.update",
        module="production",
        name_en="Reopen finished production steps",
        name_km="បើកជំហានផលិតកម្មដែលបានបញ្ចប់ឡើងវិញ",
        description_en=(
            "Reopen a finished step: it and every later step go back to draft (values kept) "
            "and are finished again in order."
        ),
        description_km=(
            "បើកជំហានដែលបានបញ្ចប់ឡើងវិញ៖ ជំហាននោះ និងជំហានបន្ទាប់ៗត្រឡប់ទៅជាព្រាងវិញ (តម្លៃនៅដដែល) "
            "ហើយត្រូវបញ្ចប់ម្តងទៀតតាមលំដាប់។"
        ),
        assignable_to=_EVERYONE,
    ),
    PermissionDef(
        code="production.delete",
        module="production",
        name_en="Cancel production batches",
        name_km="លុបចោលបាច់ផលិតកម្ម",
        description_en=(
            "Cancel a batch that is still in progress, with a reason. General manager only."
        ),
        description_km="លុបចោលបាច់ដែលកំពុងដំណើរការ ដោយបញ្ជាក់មូលហេតុ។ សម្រាប់អ្នកគ្រប់គ្រងទូទៅតែប៉ុណ្ណោះ។",
        # Cancelling is a management decision: never part of a feature level.
        assignable_to=_GM_ONLY,
    ),
]

_PRODUCTION_CODES = frozenset(p.code for p in PERMISSIONS if p.module == "production")

PERMISSIONS += [
    PermissionDef(
        code="production_plan.view",
        module="production_plan",
        name_en="View packaging plans",
        name_km="មើលផែនការវេចខ្ចប់",
        description_en=(
            "See the Production plan tab and every batch's packaging plan, and receive the "
            "production alerts (processing finished, production completed)."
        ),
        description_km=(
            "មើលផ្ទាំងផែនការវេចខ្ចប់ និងផែនការរបស់បាច់នីមួយៗ ព្រមទាំងទទួលការជូនដំណឹងផលិតកម្ម "
            "(ការផលិតរួចរាល់ ផលិតកម្មបានបញ្ចប់)។"
        ),
        # Staff too (default Off): the GM, or a supervisor up to its own level, can give it.
        assignable_to=_EVERYONE,
    ),
    PermissionDef(
        code="production_plan.manage",
        module="production_plan",
        name_en="Set packaging plans",
        name_km="កំណត់ផែនការវេចខ្ចប់",
        description_en="Fill in, edit and confirm the packaging plan that step 3 waits for.",
        description_km="បំពេញ កែប្រែ និងបញ្ជាក់ផែនការវេចខ្ចប់ ដែលជំហានទី៣ ត្រូវរង់ចាំ។",
        assignable_to=_EVERYONE,
    ),
]

_PLAN_CODES = frozenset(p.code for p in PERMISSIONS if p.module == "production_plan")

PERMISSIONS += [
    PermissionDef(
        code="inventory.view",
        module="inventory",
        name_en="View inventory",
        name_km="មើលស្តុក",
        description_en="See stock and wasted items, and where the current stock came from.",
        description_km="មើលស្តុក ទំនិញខូចខាត និងប្រភពនៃស្តុកបច្ចុប្បន្ន។",
        assignable_to=_EVERYONE,
    ),
    PermissionDef(
        code="inventory.history",
        module="inventory",
        name_en="View inventory history",
        name_km="មើលប្រវត្តិស្តុក",
        description_en=(
            "See every stock movement: the History tab, an item's recent changes and a batch's "
            "stock changes."
        ),
        description_km="មើលការកែប្រែស្តុកទាំងអស់៖ ផ្ទាំងប្រវត្តិ ការកែប្រែថ្មីៗរបស់ទំនិញ និងការកែប្រែស្តុករបស់បាច់។",
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="inventory.materials_stock",
        module="inventory",
        name_en="Add and remove material stock",
        name_km="បន្ថែម និងដកស្តុកសម្ភារៈ",
        description_en=(
            "Add stock of materials (string, skewers, sauces, bags...) and take it out with a "
            "reason."
        ),
        description_km="បន្ថែមស្តុកសម្ភារៈ (ខ្សែ ចង្កាក់ ទឹកជ្រលក់ ថង់...) និងដកចេញដោយបញ្ជាក់មូលហេតុ។",
        assignable_to=_EVERYONE,
    ),
    PermissionDef(
        code="inventory.materials_manage",
        module="inventory",
        name_en="Manage materials",
        name_km="គ្រប់គ្រងសម្ភារៈ",
        description_en="Create, rename and archive materials, and change their unit.",
        description_km="បង្កើត ប្តូរឈ្មោះ និងទុកសម្ភារៈក្នុងបណ្ណសារ ព្រមទាំងប្តូរខ្នាត។",
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="inventory.clear",
        module="inventory",
        name_en="Clear stock",
        name_km="សម្អាតស្តុក",
        description_en=(
            "Clear chosen quantities of items with a reason: production losses move to Wasted, "
            "everything else is removed. Can't be undone."
        ),
        description_km=(
            "សម្អាតបរិមាណទំនិញដែលបានជ្រើសរើស ដោយបញ្ជាក់មូលហេតុ៖ ការខាតបង់ពីផលិតកម្មផ្ទេរទៅខូចខាត "
            "ផ្សេងទៀតត្រូវដកចេញ។ មិនអាចត្រឡប់វិញបានទេ។"
        ),
        assignable_to=_MANAGERS,
    ),
    # `inventory.adjust` (set stock values) was removed: production items change only through
    # production, materials through add / remove. The sync keeps it inactive.
]

PERMISSIONS += [
    PermissionDef(
        code="orders.view",
        module="orders",
        name_en="View orders",
        name_km="មើលការបញ្ជាទិញ",
        description_en="See orders, their boxes, delivery status and returns.",
        description_km="មើលការបញ្ជាទិញ ប្រអប់ ស្ថានភាពដឹកជញ្ជូន និងទំនិញដែលបានប្រគល់មកវិញ។",
        assignable_to=_EVERYONE,
    ),
    PermissionDef(
        code="orders.create",
        module="orders",
        name_en="Record orders",
        name_km="កត់ត្រាការបញ្ជាទិញ",
        description_en=(
            "Create orders, start their delivery, mark them delivered and record what the "
            "customer returned."
        ),
        description_km=("បង្កើតការបញ្ជាទិញ ចាប់ផ្តើមដឹកជញ្ជូន កំណត់ថាបានដឹកដល់ និងកត់ត្រាទំនិញដែលអតិថិជនប្រគល់មកវិញ។"),
        assignable_to=_EVERYONE,
    ),
    PermissionDef(
        code="orders.update",
        module="orders",
        name_en="Edit orders",
        name_km="កែប្រែការបញ្ជាទិញ",
        description_en="Edit orders that haven't left for delivery yet.",
        description_km="កែប្រែការបញ្ជាទិញដែលមិនទាន់ចេញដឹកជញ្ជូន។",
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="orders.cancel",
        module="orders",
        name_en="Cancel orders",
        name_km="លុបចោលការបញ្ជាទិញ",
        description_en="Cancel an order the customer cancelled before delivery, with a reason.",
        description_km="លុបចោលការបញ្ជាទិញដែលអតិថិជនបានលុបចោលមុនពេលដឹកជញ្ជូន ដោយបញ្ជាក់មូលហេតុ។",
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="orders.review_returns",
        module="orders",
        name_en="Review returns",
        name_km="ពិនិត្យទំនិញប្រគល់មកវិញ",
        description_en=(
            "Put returned items back into stock or into wasted, and receive the order alerts "
            "(out for delivery, delivered, returned)."
        ),
        description_km=(
            "ដាក់ទំនិញដែលប្រគល់មកវិញចូលស្តុក ឬទំនិញខូចខាត ព្រមទាំងទទួលការជូនដំណឹងការបញ្ជាទិញ (ចេញដឹក បានដឹកដល់ ប្រគល់មកវិញ)។"
        ),
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="orders.export_delivery_note",
        module="orders",
        name_en="Export delivery note",
        name_km="នាំចេញប័ណ្ណដឹកជញ្ជូន",
        description_en="Download an order's delivery note as an Excel file.",
        description_km="ទាញយកប័ណ្ណដឹកជញ្ជូនរបស់ការបញ្ជាទិញជាឯកសារ Excel។",
        assignable_to=_EVERYONE,
    ),
    PermissionDef(
        code="orders.containers",
        module="orders",
        name_en="Order containers",
        name_km="ប្រអប់ការបញ្ជាទិញ",
        description_en=("Mark a box the customer didn't give back at delivery as returned later."),
        description_km="កំណត់ប្រអប់ដែលអតិថិជនមិនបានប្រគល់វិញពេលដឹកជញ្ជូន ថាបានយកមកវិញនៅពេលក្រោយ។",
        assignable_to=_EVERYONE,
    ),
]

_ORDER_CODES = frozenset(p.code for p in PERMISSIONS if p.module == "orders")

PERMISSIONS += [
    PermissionDef(
        code="preparation.view",
        module="preparation",
        name_en="View preparations",
        name_km="មើលការរៀបចំ",
        description_en="See preparations (satay sachets, packaging materials) and their figures.",
        description_km="មើលការរៀបចំ (សាតេកញ្ចប់ សម្ភារៈវេចខ្ចប់) និងតួលេខសង្ខេប។",
        assignable_to=_EVERYONE,
    ),
    PermissionDef(
        code="preparation.create",
        module="preparation",
        name_en="Record preparations",
        name_km="កត់ត្រាការរៀបចំ",
        description_en=(
            "Create preparations, fill them in and finish them (raw materials out, prepared "
            "materials in)."
        ),
        description_km="បង្កើតការរៀបចំ បំពេញ និងបញ្ចប់ (ដកវត្ថុធាតុដើមចេញ បញ្ចូលសម្ភារៈដែលរៀបចំរួច)។",
        assignable_to=_EVERYONE,
    ),
    PermissionDef(
        code="preparation.update",
        module="preparation",
        name_en="Reopen preparations",
        name_km="បើកការរៀបចំឡើងវិញ",
        description_en=(
            "Reopen finished preparations (their stock is put back), and receive the "
            "preparation alerts."
        ),
        description_km="បើកការរៀបចំដែលបានបញ្ចប់ឡើងវិញ (ស្តុកត្រូវបានដាក់ត្រឡប់វិញ) និងទទួលការជូនដំណឹងការរៀបចំ។",
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="preparation.cancel",
        module="preparation",
        name_en="Cancel preparations",
        name_km="លុបចោលការរៀបចំ",
        description_en="Cancel a preparation with a reason (a finished one puts its stock back).",
        description_km="លុបចោលការរៀបចំ ដោយបញ្ជាក់មូលហេតុ (ការរៀបចំដែលបានបញ្ចប់ ដាក់ស្តុកត្រឡប់វិញ)។",
        assignable_to=_MANAGERS,
    ),
]

PERMISSIONS += [
    PermissionDef(
        code="settings.business_info",
        module="settings",
        name_en="Edit business info",
        name_km="កែប្រែព័ត៌មានអាជីវកម្ម",
        description_en=(
            "Edit the business name, address, phone, logo and footer note printed on delivery "
            "notes."
        ),
        description_km="កែប្រែឈ្មោះ អាសយដ្ឋាន លេខទូរស័ព្ទ ឡូហ្គោ និងកំណត់សម្គាល់ខាងក្រោម ដែលបោះពុម្ពលើប័ណ្ណដឹកជញ្ជូន។",
        # Given to the general manager by the superadmin only (Business info feature).
        assignable_to=_GM_ONLY,
    ),
]

PERMISSIONS += [
    PermissionDef(
        code="audit.view",
        module="settings",
        name_en="View audit log",
        name_km="មើលកំណត់ហេតុសកម្មភាព",
        description_en=(
            "Open the audit log: who did what and when (the superadmin's own entries and access "
            "changes stay hidden)."
        ),
        description_km=(
            "បើកកំណត់ហេតុសកម្មភាព៖ អ្នកណាធ្វើអ្វី និងនៅពេលណា (កំណត់ត្រារបស់ប្រព័ន្ធ និងការផ្លាស់ប្តូរសិទ្ធិនៅតែលាក់)។"
        ),
        # Given to the general manager by the superadmin only (Audit log feature).
        assignable_to=_GM_ONLY,
    ),
]

PERMISSIONS += [
    PermissionDef(
        code="attendance.view",
        module="attendance",
        name_en="View attendance",
        name_km="មើលវត្តមាន",
        description_en="See the attendance of the employees in your scope, day by day.",
        description_km="មើលវត្តមានរបស់បុគ្គលិកក្នុងដែនគ្រប់គ្រងរបស់អ្នក តាមថ្ងៃ។",
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="attendance.correct",
        module="attendance",
        name_en="Fix attendance",
        name_km="កែវត្តមាន",
        description_en="Fix or add attendance records of employees in your scope, with a reason.",
        description_km="កែ ឬបន្ថែមកំណត់ត្រាវត្តមានរបស់បុគ្គលិកក្នុងដែនគ្រប់គ្រង ដោយបញ្ជាក់មូលហេតុ។",
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="attendance.workplace_view",
        module="attendance",
        name_en="View the workplace",
        name_km="មើលកន្លែងធ្វើការ",
        description_en="See the workplaces' location, check-in radius and default.",
        description_km="មើលទីតាំង រង្វង់ចុះវត្តមាន និងលំនាំដើមរបស់កន្លែងធ្វើការ។",
        assignable_to=_GM_ONLY,
    ),
    PermissionDef(
        code="attendance.workplace_update",
        module="attendance",
        name_en="Edit workplaces",
        name_km="កែកន្លែងធ្វើការ",
        description_en=(
            "Edit existing workplaces: name, address, position on the map and check-in radius."
        ),
        description_km="កែកន្លែងធ្វើការដែលមានស្រាប់៖ ឈ្មោះ អាសយដ្ឋាន ទីតាំងលើផែនទី និងរង្វង់ចុះវត្តមាន។",
        assignable_to=_GM_ONLY,
    ),
    PermissionDef(
        code="attendance.workplace_manage",
        module="attendance",
        name_en="Manage workplaces",
        name_km="គ្រប់គ្រងកន្លែងធ្វើការ",
        description_en=(
            "Create, delete / archive and restore workplaces, and choose the default one."
        ),
        description_km="បង្កើត លុប / ទុកក្នុងបណ្ណសារ និងស្ដារកន្លែងធ្វើការ ព្រមទាំងជ្រើសរើសកន្លែងលំនាំដើម។",
        assignable_to=_GM_ONLY,
    ),
    PermissionDef(
        code="attendance.scheduling",
        module="attendance",
        name_en="Manage scheduling",
        name_km="គ្រប់គ្រងកាលវិភាគ",
        description_en=(
            "Set tracked weekdays, holidays, shift times and the check-in / check-out rules, for "
            "one, several or all workplaces."
        ),
        description_km=(
            "កំណត់ថ្ងៃតាមដាន ថ្ងៃឈប់សម្រាក ម៉ោងវេន និងច្បាប់ចុះវត្តមាន / ចុះចេញ សម្រាប់កន្លែងធ្វើការមួយ ច្រើន ឬទាំងអស់។"
        ),
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="attendance.requests_review",
        module="attendance",
        name_en="Review attendance requests",
        name_km="ពិនិត្យសំណើវត្តមាន",
        description_en=(
            "Approve, change or reject the monthly requests of employees in your scope for "
            "covering their missing time."
        ),
        description_km=("យល់ព្រម កែ ឬបដិសេធសំណើប្រចាំខែរបស់បុគ្គលិកក្នុងដែនគ្រប់គ្រង ដើម្បីជំនួសម៉ោងដែលខ្វះ។"),
        assignable_to=_MANAGERS,
    ),
    PermissionDef(
        code="attendance.checkin_alerts",
        module="attendance",
        name_en="Attendance alerts",
        name_km="ការជូនដំណឹងវត្តមាន",
        description_en=(
            "Get an alert when an employee checks in or out, and one per shift listing who was "
            "absent or forgot to check out."
        ),
        description_km=(
            "ទទួលការជូនដំណឹងពេលបុគ្គលិកចុះវត្តមាន ឬចុះចេញ និងមួយសម្រាប់វេននីមួយៗ ដែលរាយឈ្មោះអ្នកអវត្តមាន ឬភ្លេចចុះចេញ។"
        ),
        # Given to the general manager by the superadmin only (Attendance alerts feature).
        assignable_to=_GM_ONLY,
    ),
    # `attendance.shifts_manage` (each workplace's schedule) was replaced by
    # `attendance.scheduling` (migration 0020 moved its holders). The sync keeps it inactive.
]

# --- Feature access levels -------------------------------------------------------------------

Level = Literal["off", "view", "record", "full"]
# Every level in display order. A feature uses "off" first, then any of the others in this order
# (most omit "record").
LEVELS: tuple[Level, ...] = ("off", "view", "record", "full")
Menu = Literal["workstation", "attendance", "settings"]
# Display order of the menus (GET /users/{id}/features groups by it).
MENUS: tuple[Menu, ...] = ("workstation", "attendance", "settings")


@dataclass(frozen=True)
class FeatureDef:
    """A feature the general manager switches per user: Off / View only / [Record /] Full access.

    Each level is an exact set of permission codes; a user whose permissions (restricted to the
    feature's codes) match no level is shown as "custom". `users.reset_password` and
    `permissions.grant` belong to no feature: they are managed as detailed permissions only.
    """

    code: str
    menu: Menu
    name_en: str
    name_km: str
    description_en: str
    description_km: str
    # Roles the level can be set for.
    applies_to: tuple[Role, ...]
    # Ordered level -> permission codes. Always starts with "off" -> (); order follows LEVELS.
    levels: tuple[tuple[Level, tuple[str, ...]], ...]
    # Only grantors who hold every code of the feature see it and may set it (the superadmin
    # always does). For everyone else it doesn't exist: omitted from GET /users/{id}/features,
    # FEATURE_NOT_FOUND on PUT, and its feature.set audit entries are hidden from them.
    grantor_must_hold: bool = False

    @property
    def level_map(self) -> dict[str, frozenset[str]]:
        return {level: frozenset(codes) for level, codes in self.levels}

    @property
    def codes(self) -> frozenset[str]:
        return frozenset(c for _, codes in self.levels for c in codes)


def _partner_feature(
    entity: str, name_en: str, name_km: str, desc_en: str, desc_km: str
) -> FeatureDef:
    return FeatureDef(
        code=entity,
        menu="workstation",
        name_en=name_en,
        name_km=name_km,
        description_en=desc_en,
        description_km=desc_km,
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR, Role.STAFF),
        levels=(
            ("off", ()),
            ("view", (f"{entity}.view",)),
            ("full", tuple(f"{entity}.{a}" for a in ("view", "create", "update", "delete"))),
        ),
    )


FEATURES: list[FeatureDef] = [
    _partner_feature(
        "suppliers",
        "Suppliers",
        "អ្នកផ្គត់ផ្គង់",
        "The list of suppliers, with their location and phone.",
        "បញ្ជីអ្នកផ្គត់ផ្គង់ ព្រមទាំងទីតាំង និងលេខទូរស័ព្ទ។",
    ),
    _partner_feature(
        "customers",
        "Customers",
        "អតិថិជន",
        "The list of customers, with their location and phone.",
        "បញ្ជីអតិថិជន ព្រមទាំងទីតាំង និងលេខទូរស័ព្ទ។",
    ),
    FeatureDef(
        code="production",
        menu="workstation",
        name_en="Production",
        name_km="ផលិតកម្ម",
        description_en=(
            "Production batches: intake, processing and standardize steps. Record lets "
            "someone fill in and finish steps; full access also reopens finished steps."
        ),
        description_km=(
            "បាច់ផលិតកម្ម៖ ការនាំចូល ការផលិត និងការវេចខ្ចប់។ កម្រិតកត់ត្រាអាចបំពេញ និងបញ្ចប់ជំហាន "
            "ចំណែកសិទ្ធិពេញលេញអាចបើកជំហានដែលបានបញ្ចប់ឡើងវិញបានផងដែរ។"
        ),
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR, Role.STAFF),
        levels=(
            ("off", ()),
            ("view", ("production.view",)),
            ("record", ("production.view", "production.create")),
            # production.delete (cancel) is general-manager only, outside the levels.
            ("full", ("production.view", "production.create", "production.update")),
        ),
    ),
    FeatureDef(
        code="production_plan",
        menu="workstation",
        name_en="Production plan",
        name_km="ផែនការវេចខ្ចប់",
        description_en=(
            "Packaging plans between processing and packing. View only: see plans and receive "
            "production alerts; full access: also set and confirm plans."
        ),
        description_km=(
            "ផែនការវេចខ្ចប់ រវាងការផលិត និងការវេចខ្ចប់។ មើលប៉ុណ្ណោះ៖ មើលផែនការ និងទទួលការជូនដំណឹង"
            "ផលិតកម្ម។ សិទ្ធិពេញលេញ៖ អាចកំណត់ និងបញ្ជាក់ផែនការបានផងដែរ។"
        ),
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR, Role.STAFF),
        levels=(
            ("off", ()),
            ("view", ("production_plan.view",)),
            ("full", ("production_plan.view", "production_plan.manage")),
        ),
    ),
    FeatureDef(
        code="inventory",
        menu="workstation",
        name_en="Inventory",
        name_km="ស្តុក",
        description_en=(
            "Stock and wasted items, updated by production and orders. Record also adds and "
            "removes the stock of materials (string, skewers, sauces...)."
        ),
        description_km=(
            "ស្តុក និងទំនិញខូចខាត ដែលធ្វើបច្ចុប្បន្នភាពដោយផលិតកម្ម និងការបញ្ជាទិញ។ "
            "កម្រិតកត់ត្រាអាចបន្ថែម និងដកស្តុកសម្ភារៈ (ខ្សែ ចង្កាក់ ទឹកជ្រលក់...) បានផងដែរ។"
        ),
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR, Role.STAFF),
        levels=(
            ("off", ()),
            ("view", ("inventory.view",)),
            ("record", ("inventory.view", "inventory.materials_stock")),
        ),
    ),
    FeatureDef(
        code="inventory_history",
        menu="workstation",
        name_en="Inventory history",
        name_km="ប្រវត្តិស្តុក",
        description_en=(
            "Every stock movement, an item's recent changes and a batch's stock changes."
        ),
        description_km="ការកែប្រែស្តុកទាំងអស់ ការកែប្រែថ្មីៗរបស់ទំនិញ និងការកែប្រែស្តុករបស់បាច់។",
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR),
        levels=(("off", ()), ("view", ("inventory.history",))),
        # Given by the superadmin, or by a GM who has it: invisible to anyone else.
        grantor_must_hold=True,
    ),
    FeatureDef(
        code="inventory_materials",
        menu="workstation",
        name_en="Inventory materials",
        name_km="សម្ភារៈក្នុងស្តុក",
        description_en="Create, rename, archive and restore materials, and change their unit.",
        description_km="បង្កើត ប្តូរឈ្មោះ ទុកក្នុងបណ្ណសារ និងស្តារសម្ភារៈ ព្រមទាំងប្តូរខ្នាត។",
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR),
        levels=(("off", ()), ("full", ("inventory.materials_manage",))),
    ),
    FeatureDef(
        code="inventory_clear",
        menu="workstation",
        name_en="Inventory clear",
        name_km="សម្អាតស្តុក",
        description_en=(
            "Clear stock: chosen quantities with a reason, production losses to Wasted, the rest "
            "removed. Warns about orders, production and preparations it affects. Receives the "
            "clear alerts."
        ),
        description_km=(
            "សម្អាតស្តុក៖ បរិមាណដែលបានជ្រើសរើស ដោយបញ្ជាក់មូលហេតុ ការខាតបង់ពីផលិតកម្មទៅខូចខាត "
            "ផ្សេងទៀតដកចេញ។ ព្រមានអំពីការបញ្ជាទិញ ផលិតកម្ម និងការរៀបចំដែលរងផលប៉ះពាល់។ "
            "ទទួលការជូនដំណឹងអំពីការសម្អាត។"
        ),
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR),
        levels=(("off", ()), ("full", ("inventory.clear",))),
    ),
    FeatureDef(
        code="orders",
        menu="workstation",
        name_en="Orders",
        name_km="ការបញ្ជាទិញ",
        description_en=(
            "Customer orders packed in boxes, their delivery and returns. Record lets someone "
            "create orders, start delivery and mark them delivered."
        ),
        description_km=(
            "ការបញ្ជាទិញរបស់អតិថិជនដែលវេចក្នុងប្រអប់ ការដឹកជញ្ជូន និងការប្រគល់មកវិញ។ កម្រិតកត់ត្រាអាចបង្កើត"
            "ការបញ្ជាទិញ ចាប់ផ្តើមដឹកជញ្ជូន និងកំណត់ថាបានដឹកដល់។"
        ),
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR, Role.STAFF),
        levels=(
            ("off", ()),
            ("view", ("orders.view",)),
            ("record", ("orders.view", "orders.create")),
        ),
    ),
    FeatureDef(
        code="order_management",
        menu="workstation",
        name_en="Order management",
        name_km="គ្រប់គ្រងការបញ្ជាទិញ",
        description_en="Edit and cancel orders that haven't left for delivery yet.",
        description_km="កែប្រែ និងលុបចោលការបញ្ជាទិញដែលមិនទាន់ចេញដឹកជញ្ជូន។",
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR),
        levels=(("off", ()), ("full", ("orders.update", "orders.cancel"))),
    ),
    FeatureDef(
        code="order_returns",
        menu="workstation",
        name_en="Order returns",
        name_km="ទំនិញប្រគល់មកវិញ",
        description_en=(
            "Review returned items (back to stock or wasted) and receive the order alerts."
        ),
        description_km="ពិនិត្យទំនិញដែលប្រគល់មកវិញ (ចូលស្តុក ឬខូចខាត) និងទទួលការជូនដំណឹងការបញ្ជាទិញ។",
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR),
        levels=(("off", ()), ("full", ("orders.review_returns",))),
    ),
    FeatureDef(
        code="order_export",
        menu="workstation",
        name_en="Export delivery note",
        name_km="នាំចេញប័ណ្ណដឹកជញ្ជូន",
        description_en="Download an order's delivery note as an Excel file.",
        description_km="ទាញយកប័ណ្ណដឹកជញ្ជូនរបស់ការបញ្ជាទិញជាឯកសារ Excel។",
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR, Role.STAFF),
        levels=(("off", ()), ("full", ("orders.export_delivery_note",))),
    ),
    FeatureDef(
        code="order_containers",
        menu="workstation",
        name_en="Order containers",
        name_km="ប្រអប់ការបញ្ជាទិញ",
        description_en=("Mark boxes that weren't given back at delivery as returned later."),
        description_km="កំណត់ប្រអប់ដែលមិនបានប្រគល់វិញពេលដឹកជញ្ជូន ថាបានយកមកវិញនៅពេលក្រោយ។",
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR, Role.STAFF),
        levels=(("off", ()), ("full", ("orders.containers",))),
    ),
    FeatureDef(
        code="preparation",
        menu="workstation",
        name_en="Preparation",
        name_km="ការរៀបចំ",
        description_en=(
            "Satay sachets and packaging materials made ready from raw materials. Record lets "
            "someone create, fill in and finish preparations."
        ),
        description_km=(
            "សាតេកញ្ចប់ និងសម្ភារៈវេចខ្ចប់ដែលរៀបចំពីវត្ថុធាតុដើម។ កម្រិតកត់ត្រាអាចបង្កើត បំពេញ និងបញ្ចប់ការរៀបចំ។"
        ),
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR, Role.STAFF),
        levels=(
            ("off", ()),
            ("view", ("preparation.view",)),
            ("record", ("preparation.view", "preparation.create")),
        ),
    ),
    FeatureDef(
        code="preparation_management",
        menu="workstation",
        name_en="Preparation management",
        name_km="គ្រប់គ្រងការរៀបចំ",
        description_en="Reopen and cancel preparations, and receive the preparation alerts.",
        description_km="បើកឡើងវិញ និងលុបចោលការរៀបចំ ព្រមទាំងទទួលការជូនដំណឹងការរៀបចំ។",
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR),
        levels=(("off", ()), ("full", ("preparation.update", "preparation.cancel"))),
    ),
    FeatureDef(
        code="attendance",
        menu="attendance",
        name_en="Attendance",
        name_km="វត្តមាន",
        description_en="See each day's attendance of the employees in your scope.",
        description_km="មើលវត្តមានប្រចាំថ្ងៃរបស់បុគ្គលិកក្នុងដែនគ្រប់គ្រងរបស់អ្នក។",
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR),
        levels=(("off", ()), ("view", ("attendance.view",))),
    ),
    FeatureDef(
        code="attendance_corrections",
        menu="attendance",
        name_en="Attendance corrections",
        name_km="កែវត្តមាន",
        description_en="Fix attendance records or add a missing one, always with a reason.",
        description_km="កែកំណត់ត្រាវត្តមាន ឬបន្ថែមកំណត់ត្រាដែលខ្វះ ដោយបញ្ជាក់មូលហេតុជានិច្ច។",
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR),
        levels=(("off", ()), ("full", ("attendance.correct",))),
    ),
    FeatureDef(
        code="attendance_workplace",
        menu="attendance",
        name_en="Workplaces",
        name_km="កន្លែងធ្វើការ",
        description_en=(
            "Where people check in: view only shows the workplaces, record also edits existing "
            "ones (name, address, location, radius), full access also creates, deletes, restores "
            "them and sets the default. Schedules are in Scheduling."
        ),
        description_km=(
            "កន្លែងដែលបុគ្គលិកចុះវត្តមាន៖ មើលប៉ុណ្ណោះបង្ហាញកន្លែងធ្វើការ កត់ត្រាកែកន្លែងដែលមានស្រាប់ "
            "(ឈ្មោះ អាសយដ្ឋាន ទីតាំង រង្វង់) ចំណែកសិទ្ធិពេញលេញបង្កើត លុប ស្ដារ និងកំណត់លំនាំដើមផងដែរ។"
        ),
        # Only the superadmin manages the GM, so only it sets this.
        applies_to=(Role.GENERAL_MANAGER,),
        levels=(
            ("off", ()),
            ("view", ("attendance.workplace_view",)),
            ("record", ("attendance.workplace_view", "attendance.workplace_update")),
            (
                "full",
                (
                    "attendance.workplace_view",
                    "attendance.workplace_update",
                    "attendance.workplace_manage",
                ),
            ),
        ),
    ),
    FeatureDef(
        code="attendance_scheduling",
        menu="attendance",
        name_en="Attendance scheduling",
        name_km="កាលវិភាគវត្តមាន",
        description_en=(
            "Tracked weekdays, holidays, shift times and rules, per workplace or for all of them. "
            "Adding a holiday for past days removes the attendance recorded on them."
        ),
        description_km=(
            "ថ្ងៃតាមដាន ថ្ងៃឈប់សម្រាក ម៉ោងវេន និងច្បាប់ តាមកន្លែងធ្វើការ ឬសម្រាប់ទាំងអស់។ "
            "ការបន្ថែមថ្ងៃឈប់សម្រាកលើថ្ងៃកន្លងមក នឹងលុបវត្តមានដែលបានកត់ត្រានៅថ្ងៃទាំងនោះ។"
        ),
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR),
        levels=(("off", ()), ("full", ("attendance.scheduling",))),
        # Given by the superadmin, or by a GM who has it: invisible to anyone else.
        grantor_must_hold=True,
    ),
    FeatureDef(
        code="attendance_requests",
        menu="attendance",
        name_en="Attendance requests",
        name_km="សំណើវត្តមាន",
        description_en=(
            "Review the monthly requests of employees in your scope (salary cut / unpaid extra "
            "work for missing time): approve, approve with changes or reject."
        ),
        description_km=(
            "ពិនិត្យសំណើប្រចាំខែរបស់បុគ្គលិកក្នុងដែនគ្រប់គ្រង (កាត់ប្រាក់ខែ / ធ្វើការបន្ថែមដោយគ្មានប្រាក់ "
            "ដើម្បីជំនួសម៉ោងដែលខ្វះ)៖ យល់ព្រម យល់ព្រមដោយកែប្រែ ឬបដិសេធ។"
        ),
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR),
        levels=(("off", ()), ("full", ("attendance.requests_review",))),
    ),
    FeatureDef(
        code="attendance_checkin_alerts",
        menu="attendance",
        name_en="Attendance alerts",
        name_km="ការជូនដំណឹងវត្តមាន",
        description_en=(
            "Alerts (bell and Telegram) as employees check in and out, and one message per shift "
            "listing who was absent or forgot to check out."
        ),
        description_km=(
            "ការជូនដំណឹង (កណ្ដឹង និង Telegram) ពេលបុគ្គលិកចុះវត្តមាន និងចុះចេញ "
            "ព្រមទាំងសារមួយសម្រាប់វេននីមួយៗ ដែលរាយឈ្មោះអ្នកអវត្តមាន ឬភ្លេចចុះចេញ។"
        ),
        # Only the superadmin manages the GM, so only it sets this. Full by default.
        applies_to=(Role.GENERAL_MANAGER,),
        levels=(("off", ()), ("full", ("attendance.checkin_alerts",))),
    ),
    FeatureDef(
        code="staff_management",
        menu="settings",
        name_en="Staff management",
        name_km="គ្រប់គ្រងបុគ្គលិក",
        description_en=(
            "See staff accounts; record also adds staff, full access also edits their info."
        ),
        description_km=(
            "មើលគណនីបុគ្គលិក។ កម្រិតកត់ត្រាអាចបន្ថែមបុគ្គលិក ចំណែកសិទ្ធិពេញលេញអាចកែប្រែព័ត៌មានរបស់ពួកគេបានផងដែរ។"
        ),
        applies_to=(Role.GENERAL_MANAGER, Role.SUPERVISOR),
        # Supervisors never deactivate users (users.delete is general-manager only).
        levels=(
            ("off", ()),
            ("view", ("users.view",)),
            ("record", ("users.view", "users.create")),
            ("full", ("users.view", "users.create", "users.update")),
        ),
    ),
    FeatureDef(
        code="staff_access",
        menu="settings",
        name_en="Staff access",
        name_km="សិទ្ធិបុគ្គលិក",
        description_en="Can set what staff can use, up to their own access.",
        description_km="អាចកំណត់អ្វីដែលបុគ្គលិកអាចប្រើបាន មិនលើសសិទ្ធិរបស់ខ្លួនឡើយ។",
        applies_to=(Role.SUPERVISOR,),
        levels=(("off", ()), ("full", ("users.manage_access",))),
    ),
    FeatureDef(
        code="business_info",
        menu="settings",
        name_en="Business info",
        name_km="ព័ត៌មានអាជីវកម្ម",
        description_en=(
            "Edit the business name, address, phone, logo and footer note on delivery notes."
        ),
        description_km="កែប្រែឈ្មោះ អាសយដ្ឋាន លេខទូរស័ព្ទ ឡូហ្គោ និងកំណត់សម្គាល់ខាងក្រោម លើប័ណ្ណដឹកជញ្ជូន។",
        # Only the superadmin manages the GM, so only it can turn this on.
        applies_to=(Role.GENERAL_MANAGER,),
        levels=(("off", ()), ("full", ("settings.business_info",))),
    ),
    FeatureDef(
        code="audit_log",
        menu="settings",
        name_en="Audit log",
        name_km="កំណត់ហេតុសកម្មភាព",
        description_en="See the audit log: who did what and when.",
        description_km="មើលកំណត់ហេតុសកម្មភាព៖ អ្នកណាធ្វើអ្វី និងនៅពេលណា។",
        # Only the superadmin manages the GM, so only it can turn this on. Off by default.
        applies_to=(Role.GENERAL_MANAGER,),
        levels=(("off", ()), ("view", ("audit.view",))),
    ),
]

FEATURES_BY_CODE: dict[str, FeatureDef] = {f.code: f for f in FEATURES}


def _feature_defaults(role: Role, levels: dict[str, Level]) -> frozenset[str]:
    codes: set[str] = set()
    for feature in FEATURES:
        if role in feature.applies_to:
            codes |= feature.level_map[levels.get(feature.code, "off")]
    return frozenset(codes)


# Granted automatically when a user of this role is created (limited to what the creator holds).
DEFAULT_PERMISSIONS: dict[Role, frozenset[str]] = {
    # users.manage_access is supervisor-only: the GM sets access with permissions.grant.
    Role.GENERAL_MANAGER: frozenset(
        p.code
        for p in PERMISSIONS
        if p.module == "users" and Role.GENERAL_MANAGER in p.assignable_to
    )
    | _PARTNER_CODES
    | _PRODUCTION_CODES
    | _PLAN_CODES
    # Inventory Record, Inventory materials and Inventory clear Full; Inventory history is Off
    # until the superadmin allows it.
    | {
        "inventory.view",
        "inventory.materials_stock",
        "inventory.materials_manage",
        "inventory.clear",
    }
    # Orders Record, management, returns, export and containers Full.
    | _ORDER_CODES
    # Preparation Record, preparation management Full.
    | {"preparation.view", "preparation.create", "preparation.update", "preparation.cancel"}
    # Attendance view + corrections + request review + check-in alerts; the workplace view only
    # (editing it and scheduling are the superadmin's to allow).
    | {
        "attendance.view",
        "attendance.correct",
        "attendance.workplace_view",
        "attendance.requests_review",
        "attendance.checkin_alerts",
    },
    # Workstation features at full access, except the production plan (off: the GM decides who
    # plans). Staff: view them and set their access; adding or editing staff is the GM's call.
    Role.SUPERVISOR: _feature_defaults(
        Role.SUPERVISOR,
        {
            "suppliers": "full",
            "customers": "full",
            "production": "full",
            "production_plan": "off",
            # Record: add and remove material stock; creating / archiving materials is the GM's
            # to allow.
            "inventory": "record",
            "inventory_history": "off",
            "inventory_materials": "off",
            "inventory_clear": "off",
            # Orders Record; editing, cancelling and reviewing returns are the GM's to allow.
            "orders": "record",
            "order_management": "off",
            "order_returns": "off",
            "order_export": "off",
            "order_containers": "off",
            # Preparation Record; reopening and cancelling are the GM's to allow.
            "preparation": "record",
            "preparation_management": "off",
            # Attendance: the GM decides which supervisors see and fix their team's attendance.
            "attendance": "off",
            "attendance_corrections": "off",
            "attendance_scheduling": "off",
            "attendance_requests": "off",
            "staff_management": "view",
            "staff_access": "full",
        },
    ),
    # Every feature off (the production plan included: the GM or a supervisor gives it).
    Role.STAFF: _feature_defaults(Role.STAFF, {}),
}


class FeatureRegistryError(RuntimeError):
    """FEATURES references a permission that is unknown or can't be held by one of its roles."""


def validate_features(
    features: list[FeatureDef] | None = None, permissions: list[PermissionDef] | None = None
) -> None:
    """Fail fast when FEATURES doesn't match PERMISSIONS. Runs at import time and at startup."""
    features = FEATURES if features is None else features
    perms = {p.code: p for p in (PERMISSIONS if permissions is None else permissions)}
    for f in features:
        if f.menu not in MENUS:
            raise FeatureRegistryError(f"feature {f.code}: unknown menu {f.menu!r}")
        levels = [level for level, _ in f.levels]
        if not levels or levels[0] != "off" or f.level_map["off"]:
            raise FeatureRegistryError(f"feature {f.code}: first level must be 'off' with no codes")
        if any(level not in LEVELS for level in levels) or levels != sorted(
            set(levels), key=LEVELS.index
        ):
            # Known levels, no duplicates, in LEVELS order ("record" is optional).
            raise FeatureRegistryError(f"feature {f.code}: invalid levels {levels}")
        for code in sorted(f.codes):
            perm = perms.get(code)
            if perm is None:
                raise FeatureRegistryError(f"feature {f.code}: unknown permission {code}")
            missing = [r.value for r in f.applies_to if r not in perm.assignable_to]
            if missing:
                raise FeatureRegistryError(
                    f"feature {f.code}: permission {code} is not assignable to {missing}"
                )
            # Setting a level bypasses per-permission grant rules; don't let it bypass these.
            if perm.grantable_by:
                raise FeatureRegistryError(
                    f"feature {f.code}: permission {code} has grantable_by restrictions"
                )


validate_features()

PERMISSION_ORDER: dict[str, int] = {p.code: i for i, p in enumerate(PERMISSIONS)}
MODULE_ORDER: dict[str, int] = {m.code: i for i, m in enumerate(MODULES)}
MODULES_BY_CODE: dict[str, ModuleDef] = {m.code: m for m in MODULES}
