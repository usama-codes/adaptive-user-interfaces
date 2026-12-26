# frozen_string_literal: true

#-- copyright
# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
#++

require "spec_helper"

RSpec.describe "Assistant page", type: :rails_request do
  let(:user) { create(:user) }
  let(:assistant_button) { "[data-test-selector='adaptive-assistant-button'][href='/my/assistant']" }

  context "when logged in" do
    before { login_as(user) }

    it "shows the conversation list, the conversation and the side column" do
      get "/my/assistant"

      expect(response).to have_http_status(:ok)
      expect(page).to have_css("#aiw-assistant-page .aiw-assistant__list")
      expect(page).to have_css("#aiw-assistant-page .aiw-assistant__conversation")
      expect(page).to have_css("#aiw-assistant-page .aiw-assistant__active")
      expect(page).to have_css("#aiw-assistant-settings")
      expect(page).to have_css("script[src*='assistant-page']", visible: :all)
    end

    it "has the Assistant button in the top bar on every page" do
      get "/my/page"

      expect(page).to have_css(assistant_button, text: "Assistant")
    end

    context "when an administrator turned suggestions off",
            with_settings: { plugin_openproject_adaptive_intent_widget: { "implicit_signals" => "0" } } do
      it "says so instead of the suggestion settings" do
        get "/my/assistant"

        expect(page).to have_css(".aiw-assistant__settings-off")
      end
    end

    context "in the baseline study build" do
      before do
        allow(OpenProject::AdaptiveIntentWidget).to receive(:study_condition).and_return("baseline")
      end

      it "has no Assistant page" do
        get "/my/assistant"

        expect(response).to have_http_status(:not_found)
      end

      it "has no Assistant button" do
        get "/my/page"

        expect(page).to have_no_css(assistant_button)
      end
    end
  end

  context "when not logged in" do
    it "sends the visitor to sign in" do
      get "/my/assistant"

      expect(response).to redirect_to(%r{/login})
    end

    it "has no Assistant button" do
      get "/login"

      expect(page).to have_no_css(assistant_button)
    end
  end
end
