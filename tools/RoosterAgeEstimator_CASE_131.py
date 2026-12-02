"""Chicken Age Estimator browser test CASE-131."""

import sys
from pathlib import Path

if __name__ == "__main__":
    from run_automation import main

    raise SystemExit(main(["131", *sys.argv[1:]]))

from tools.automation_browser import expect
from tools.rooster_age_browser import RoosterAgeBrowserCase
from tools.selenium_audit import emulate_viewport


class RoosterAgeEstimatorCase131(RoosterAgeBrowserCase):
    def test_case_131_quick_estimate_requires_photo(self):
        self.submit_without_photo('age_only')

    def test_photo_preview_can_be_replaced_and_removed(self):
        self.open_estimator()
        example = self.page.locator('#estimatorPhotoGuide img')
        expect(example).to_be_visible()
        self.page.wait_for_function('img => img.complete && img.naturalWidth > 0', arg=example.element_handle())
        upload = self.page.locator('#photos')
        photo = Path(__file__).resolve().parents[1] / 'smartpoultry/core/testdata/full_chicken.jpg'
        upload.element_handle().send_keys(str(photo))
        preview = self.page.locator('#roosterCards img')
        expect(preview).to_be_visible()
        self.page.wait_for_function('img => img.complete && img.naturalWidth > 0', arg=preview.element_handle())
        expect(self.page.locator('#chooseEstimatorPhoto')).to_have_text('Change Photo')
        expect(self.page.locator('#roosterCards figcaption')).to_have_text(photo.name)

        self.page.driver.execute_script('''
            const input = document.getElementById('photos');
            const nextPhoto = new File([input.files[0]], 'replacement.jpg', {type: 'image/jpeg'});
            const transfer = new DataTransfer();
            transfer.items.add(nextPhoto);
            document.getElementById('estimatorDropzone').dispatchEvent(
                new DragEvent('drop', {dataTransfer: transfer, bubbles: true, cancelable: true})
            );
        ''')
        expect(self.page.locator('#roosterCards figcaption')).to_have_text('replacement.jpg')

        emulate_viewport(self.page, 390, 844, mobile=True)
        self.assertTrue(self.page.driver.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.page.get_by_role('button', name='Remove', exact=True).click()
        expect(upload).to_have_value('')
        expect(self.page.locator('#roosterCards img')).to_have_count(0)
        expect(self.page.locator('#chooseEstimatorPhoto')).to_have_text('Choose Photo')
        self.assertTrue(upload.evaluate('input => input.validity.valueMissing'))
