# frozen_string_literal: true

#-- copyright
# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
#++

module OpenProject::AdaptiveIntentWidget
  class Engine < ::Rails::Engine
    engine_name :openproject_adaptive_intent_widget

    include OpenProject::Plugins::ActsAsOpEngine

    register "openproject-adaptive_intent_widget",
             author_url: "https://www.openproject.org",
             settings: {
               default: { "implicit_signals" => true },
               partial: "settings/openproject_adaptive_intent_widget"
             },
             bundled: false

    initializer "openproject_adaptive_intent_widget.assets" do |app|
      app.config.assets.paths << Rails.root.join("widget")
      app.config.assets.precompile += %w(
        adaptive-intent-widget.js
        adaptive-intent-widget.css
        assistant-page.js
        assistant-page.css
        component-renderer.js
        component-renderer.css
        component-slots.js
        study-recorder.js
        study-recorder.css
      )
    end

    config.to_prepare do
      OpenProject::AdaptiveIntentWidget::Hooks
    end
  end
end
