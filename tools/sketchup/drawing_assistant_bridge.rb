# Drawing assistant: starts the SketchUp bridge (tools/sketchup/su_bridge.rb) every time SketchUp opens.
# Installed by copying this file into SketchUp's Plugins folder:
#   %APPDATA%\SketchUp\SketchUp 2026\SketchUp\Plugins\drawing_assistant_bridge.rb
# To stop it starting: delete that copy. To stop the running bridge: SuBridge.stop in the Ruby Console.
module DrawingAssistantBridgeLoader
  BRIDGE = 'C:/Users/Nino/Drawing assistant/tools/sketchup/su_bridge.rb'

  def self.start
    return unless File.exist?(BRIDGE)
    return if defined?(SuBridge) && SuBridge.running?
    load BRIDGE
  rescue Exception => e
    puts "Drawing assistant bridge did not start: #{e.message}"
  end
end

# start once SketchUp has finished opening (a model and the UI exist by then)
UI.start_timer(2.0, false) { DrawingAssistantBridgeLoader.start }
