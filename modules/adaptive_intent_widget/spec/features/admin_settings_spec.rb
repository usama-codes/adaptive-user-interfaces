# frozen_string_literal: true

#-- copyright
# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
#++

require "spec_helper"

RSpec.describe "Admin adaptive intent widget plugin settings" do
  shared_let(:admin) { create(:admin) }

  current_user { admin }

  it "shows suggestions as on and lets an administrator turn them off for everyone" do
    visit "/admin/settings/plugin/openproject_adaptive_intent_widget"

    expect(page).to have_checked_field("Suggest changes users repeat")

    uncheck "Suggest changes users repeat"
    click_button "Apply"

    expect(page).to have_current_path("/admin/settings/plugin/openproject_adaptive_intent_widget")
    expect_flash(message: I18n.t(:notice_successful_update))
    expect(page).to have_unchecked_field("Suggest changes users repeat")
    expect(OpenProject::AdaptiveIntentWidget.implicit_signals_enabled?).to be(false)
  end
end
