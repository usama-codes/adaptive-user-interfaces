# frozen_string_literal: true

module OpenProject::AdaptiveIntentWidget
  class Engine < ::Rails::Engine
    engine_name :openproject_adaptive_intent_widget

    include OpenProject::Plugins::ActsAsOpEngine

    register "openproject-adaptive_intent_widget",
             author_url: "https://www.openproject.org",
             bundled: false

    initializer "openproject_adaptive_intent_widget.assets" do |app|
      app.config.assets.paths << Rails.root.join("widget")
      app.config.assets.precompile += %w(
        adaptive-intent-widget.js
        adaptive-intent-widget.css
      )
    end

    config.to_prepare do
      OpenProject::AdaptiveIntentWidget::Hooks
    end
  end
end
