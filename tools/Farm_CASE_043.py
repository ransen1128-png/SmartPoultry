"""Farm browser test CASE-043."""

import sys

if __name__ == "__main__":
    from run_automation import main

    raise SystemExit(main(["43", *sys.argv[1:]]))

from tools.automation_browser import expect


from tools.farm_workflows_browser import FarmWorkflowCase


class FarmCase043(FarmWorkflowCase):
    def test_case_043_farm(self):
        self.open_farms()
        expect(self.page.locator('[data-main-branch-label]')).to_have_count(0)
        self.page.get_by_role('button', name='Add Branch', exact=True).click()
        form = self.page.locator('#addBranchForm')
        form.get_by_label('Branch Name', exact=True).fill(self.branch_name)
        address_fields = {
            'Province': 'Cebu', 'City or municipality': 'Cebu City',
            'Barangay': 'Lahug', 'Sitio / Barrio': 'Upper Hill',
        }
        for label, value in address_fields.items():
            form.get_by_label(label, exact=True).fill(value)
        form.get_by_label('Contact Number', exact=True).fill('09123456789')
        form.get_by_role('button', name='Add Branch', exact=True).click()
        expect(self.page.locator('[data-farm-row] [data-main-branch-label]')).to_have_text('Main Branch')
        row = self.page.locator('#branchList tr[data-branch-id]')
        expect(row).to_have_count(1)
        expect(row.get_by_role('cell', name=self.branch_name, exact=True)).to_be_visible()
        branch = self.farm.branches.get()
        self.assertEqual(branch.display_address, 'Upper Hill, Lahug, Cebu City, Cebu')
        self.assertFalse(branch.address_needs_completion)
