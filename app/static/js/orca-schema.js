// Complete OrcaSlicer process & filament override schema for Spooldog's full settings editor.
// Every entry maps to an exact OrcaSlicer project_settings.config key (plus optional Spooldog
// structured preset key `pkey`, unit, choices, and `auto` math key when dynamically computed).

export const ORCA_TABS = [
  {
    id: 'quality',
    label: 'Quality',
    sections: [
      {
        title: 'Layer height',
        fields: [
          { key: 'layer_height', pkey: 'layer_height', label: 'Layer height', type: 'number', step: '0.02', min: 0.04, max: 1.2, unit: 'mm' },
          { key: 'initial_layer_print_height', pkey: 'first_layer_height', label: 'First layer height', type: 'number', step: '0.02', min: 0.04, max: 1.2, unit: 'mm', auto: 'initHeight' },
          { key: 'adaptive_layer_height', label: 'Adaptive layer height', type: 'checkbox' },
        ],
      },
      {
        title: 'Line width',
        fields: [
          { key: 'line_width', label: 'Default', type: 'number', step: '0.01', min: 0.1, max: 3, unit: 'mm', auto: 'lineWidth' },
          { key: 'initial_layer_line_width', label: 'Initial layer', type: 'number', step: '0.01', min: 0.1, max: 3, unit: 'mm', auto: 'initWidth' },
          { key: 'outer_wall_line_width', label: 'Outer wall', type: 'number', step: '0.01', min: 0.1, max: 3, unit: 'mm', auto: 'outerWall' },
          { key: 'inner_wall_line_width', label: 'Inner wall', type: 'number', step: '0.01', min: 0.1, max: 3, unit: 'mm', auto: 'lineWidth' },
          { key: 'top_surface_line_width', label: 'Top surface', type: 'number', step: '0.01', min: 0.1, max: 3, unit: 'mm', auto: 'outerWall' },
          { key: 'sparse_infill_line_width', label: 'Sparse infill', type: 'number', step: '0.01', min: 0.1, max: 3, unit: 'mm', auto: 'lineWidth' },
          { key: 'internal_solid_infill_line_width', label: 'Internal solid infill', type: 'number', step: '0.01', min: 0.1, max: 3, unit: 'mm', auto: 'lineWidth' },
          { key: 'support_line_width', label: 'Support', type: 'number', step: '0.01', min: 0.1, max: 3, unit: 'mm', auto: 'outerWall' },
        ],
      },
      {
        title: 'Seam',
        fields: [
          { key: 'seam_position', pkey: 'seam_position', label: 'Seam position', type: 'select', options: [['aligned', 'Aligned'], ['nearest', 'Nearest'], ['back', 'Back'], ['random', 'Random']] },
          { key: 'seam_slope_type', label: 'Scarf joint seam', type: 'select', options: [['', 'Default'], ['none', 'None'], ['contour', 'Contour'], ['contour_and_hole', 'Contour and hole']] },
          { key: 'seam_slope_entire_loop', label: 'Scarf around entire wall', type: 'checkbox' },
          { key: 'seam_slope_start_height', label: 'Scarf start height', type: 'text', placeholder: '0%' },
          { key: 'seam_slope_steps', label: 'Scarf steps', type: 'number', step: '1', min: 1, max: 50 },
          { key: 'seam_gap', label: 'Seam gap', type: 'text', placeholder: '10%' },
          { key: 'wipe_on_loops', label: 'Wipe on loops', type: 'checkbox' },
          { key: 'role_based_wipe_speed', label: 'Role-based wipe speed', type: 'checkbox' },
        ],
      },
      {
        title: 'Precision',
        fields: [
          { key: 'slice_closing_radius', label: 'Slice gap closing radius', type: 'number', step: '0.005', min: 0, max: 2, unit: 'mm' },
          { key: 'resolution', label: 'Resolution', type: 'number', step: '0.002', min: 0, max: 1, unit: 'mm' },
          { key: 'enable_arc_fitting', label: 'Arc fitting', type: 'checkbox' },
          { key: 'xy_hole_compensation', label: 'X-Y hole compensation', type: 'number', step: '0.02', min: -2, max: 2, unit: 'mm' },
          { key: 'xy_contour_compensation', label: 'X-Y contour compensation', type: 'number', step: '0.02', min: -2, max: 2, unit: 'mm' },
          { key: 'elefant_foot_compensation', pkey: 'elefant_foot', label: 'Elephant foot compensation', type: 'number', step: '0.05', min: 0, max: 1, unit: 'mm' },
          { key: 'elefant_foot_compensation_layers', label: 'Elephant foot layers', type: 'number', step: '1', min: 1, max: 10, unit: 'layers' },
          { key: 'precise_outer_wall', label: 'Precise wall', type: 'checkbox' },
          { key: 'precise_z_height', label: 'Precise Z height', type: 'checkbox' },
        ],
      },
      {
        title: 'Ironing',
        fields: [
          { key: 'ironing_type', pkey: 'ironing', label: 'Ironing type', type: 'select', options: [['no ironing', 'No ironing'], ['top', 'All top surfaces'], ['topmost', 'Topmost surface only'], ['all solid', 'All solid layers']] },
          { key: 'ironing_pattern', label: 'Ironing pattern', type: 'select', options: [['', 'Default'], ['zig-zag', 'Rectilinear'], ['concentric', 'Concentric']] },
          { key: 'ironing_speed', label: 'Ironing speed', type: 'number', step: '5', min: 5, max: 200, unit: 'mm/s' },
          { key: 'ironing_flow', label: 'Ironing flow', type: 'text', placeholder: '10%' },
          { key: 'ironing_spacing', label: 'Ironing line spacing', type: 'number', step: '0.02', min: 0.05, max: 1, unit: 'mm' },
        ],
      },
      {
        title: 'Wall generator',
        fields: [
          { key: 'wall_generator', pkey: 'wall_generator', label: 'Wall generator', type: 'select', options: [['classic', 'Classic'], ['arachne', 'Arachne']] },
          { key: 'wall_transition_angle', label: 'Wall transitioning threshold angle', type: 'number', step: '1', min: 1, max: 60, unit: '°' },
          { key: 'wall_transition_filter_deviation', label: 'Wall transitioning filter margin', type: 'text', placeholder: '25%' },
          { key: 'wall_distribution_count', label: 'Wall distribution count', type: 'number', step: '1', min: 1, max: 10 },
          { key: 'min_bead_width', label: 'Minimum wall width', type: 'text', placeholder: '85%' },
          { key: 'min_feature_size', label: 'Minimum feature size', type: 'text', placeholder: '25%' },
        ],
      },
      {
        title: 'Walls and surfaces',
        fields: [
          { key: 'wall_sequence', pkey: 'wall_order', label: 'Walls printing order', type: 'select', options: [['inner wall/outer wall', 'Inner / Outer'], ['outer wall/inner wall', 'Outer / Inner'], ['inner wall/outer wall/infill', 'Inner / Outer / Infill']] },
          { key: 'is_infill_first', label: 'Print infill first', type: 'checkbox' },
          { key: 'filament_flow_ratio', pkey: 'flow_ratio', label: 'Flow ratio', type: 'number', step: '0.01', min: 0.5, max: 1.5 },
          { key: 'top_solid_infill_flow_ratio', label: 'Top surface flow ratio', type: 'number', step: '0.01', min: 0.5, max: 1.5 },
          { key: 'bottom_solid_infill_flow_ratio', label: 'Bottom surface flow ratio', type: 'number', step: '0.01', min: 0.5, max: 1.5 },
          { key: 'only_one_wall_top', label: 'Only one wall on top surfaces', type: 'checkbox' },
          { key: 'only_one_wall_first_layer', label: 'Only one wall on first layer', type: 'checkbox' },
          { key: 'reduce_crossing_wall', label: 'Avoid crossing walls', type: 'checkbox' },
          { key: 'bridge_flow', label: 'Bridge flow', type: 'number', step: '0.02', min: 0.5, max: 1.5 },
          { key: 'thick_bridges', label: 'Thick bridges', type: 'checkbox' },
        ],
      },
    ],
  },
  {
    id: 'strength',
    label: 'Strength',
    sections: [
      {
        title: 'Walls',
        fields: [
          { key: 'wall_loops', pkey: 'walls', label: 'Wall loops', type: 'number', step: '1', min: 1, max: 12 },
          { key: 'alternate_extra_wall', label: 'Alternate extra wall', type: 'checkbox' },
          { key: 'detect_thin_wall', label: 'Detect thin walls', type: 'checkbox' },
          { key: 'detect_overhang_wall', label: 'Detect overhang walls', type: 'checkbox' },
        ],
      },
      {
        title: 'Top/bottom shells',
        fields: [
          { key: 'top_surface_pattern', label: 'Top surface pattern', type: 'select', options: [['', 'Default'], ['monotonicline', 'Monotonic line'], ['monotonic', 'Monotonic'], ['rectilinear', 'Rectilinear'], ['alignedrectilinear', 'Aligned rectilinear'], ['concentric', 'Concentric'], ['hilbertcurve', 'Hilbert curve'], ['archimedeanchords', 'Archimedean chords'], ['octagramspiral', 'Octagram spiral']] },
          { key: 'top_shell_layers', pkey: 'top_layers', label: 'Top shell layers', type: 'number', step: '1', min: 1, max: 20, unit: 'layers' },
          { key: 'top_shell_thickness', label: 'Top shell thickness', type: 'number', step: '0.1', min: 0, max: 10, unit: 'mm' },
          { key: 'bottom_surface_pattern', label: 'Bottom surface pattern', type: 'select', options: [['', 'Default'], ['monotonic', 'Monotonic'], ['monotonicline', 'Monotonic line'], ['rectilinear', 'Rectilinear'], ['concentric', 'Concentric'], ['hilbertcurve', 'Hilbert curve']] },
          { key: 'bottom_shell_layers', pkey: 'bottom_layers', label: 'Bottom shell layers', type: 'number', step: '1', min: 1, max: 20, unit: 'layers' },
          { key: 'bottom_shell_thickness', label: 'Min bottom thickness', type: 'number', step: '0.1', min: 0, max: 10, unit: 'mm' },
          { key: 'internal_solid_infill_pattern', label: 'Internal solid infill pattern', type: 'select', options: [['', 'Default'], ['monotonic', 'Monotonic'], ['rectilinear', 'Rectilinear'], ['concentric', 'Concentric']] },
          { key: 'ensure_vertical_shell_thickness', label: 'Ensure vertical shell thickness', type: 'select', options: [['', 'Default'], ['all', 'All'], ['ensure_moderate', 'Moderate'], ['ensure_critical_only', 'Critical only'], ['none', 'None']] },
        ],
      },
      {
        title: 'Infill',
        fields: [
          { key: 'sparse_infill_density', pkey: 'infill', label: 'Sparse infill density', type: 'number', step: '5', min: 0, max: 100, unit: '%' },
          { key: 'sparse_infill_pattern', pkey: 'infill_pattern', label: 'Sparse infill pattern', type: 'select', options: [['gyroid', 'Gyroid'], ['grid', 'Grid'], ['cubic', 'Cubic'], ['adaptivecubic', 'Adaptive cubic'], ['crosshatch', 'Crosshatch'], ['triangles', 'Triangles'], ['rectilinear', 'Rectilinear'], ['lightning', 'Lightning']] },
          { key: 'infill_wall_overlap', pkey: 'infill_overlap', label: 'Infill/wall overlap', type: 'number', step: '5', min: 0, max: 80, unit: '%' },
          { key: 'infill_direction', label: 'Sparse infill direction', type: 'number', step: '15', min: 0, max: 360, unit: '°' },
          { key: 'infill_anchor', label: 'Sparse infill anchor length', type: 'text', placeholder: '400%' },
          { key: 'infill_anchor_max', label: 'Max length of infill anchor', type: 'number', step: '1', min: 0, max: 100, unit: 'mm' },
          { key: 'infill_combination', label: 'Infill combination', type: 'checkbox' },
          { key: 'detect_narrow_internal_solid_infill', label: 'Detect narrow solid infill', type: 'checkbox' },
          { key: 'gap_infill_speed', label: 'Gap fill speed (0 = off)', type: 'number', step: '10', min: 0, max: 500, unit: 'mm/s' },
          { key: 'filter_out_gap_fill', label: 'Filter out tiny gaps', type: 'number', step: '0.05', min: 0, max: 5, unit: 'mm' },
        ],
      },
    ],
  },
  {
    id: 'speed',
    label: 'Speed',
    sections: [
      {
        title: 'Initial layer speed',
        fields: [
          { key: 'initial_layer_speed', pkey: 'first_layer_speed', label: 'Initial layer', type: 'number', step: '5', min: 5, max: 200, unit: 'mm/s' },
          { key: 'initial_layer_infill_speed', label: 'Initial layer infill', type: 'number', step: '5', min: 5, max: 300, unit: 'mm/s' },
          { key: 'initial_layer_travel_speed', label: 'Initial layer travel', type: 'text', placeholder: '100%' },
          { key: 'slow_down_layers', label: 'Number of slow layers', type: 'number', step: '1', min: 0, max: 20, unit: 'layers' },
        ],
      },
      {
        title: 'Other layers speed',
        fields: [
          { key: 'outer_wall_speed', pkey: 'outer_wall_speed', label: 'Outer wall', type: 'number', step: '5', min: 5, max: 600, unit: 'mm/s' },
          { key: 'inner_wall_speed', pkey: 'inner_wall_speed', label: 'Inner wall', type: 'number', step: '5', min: 5, max: 600, unit: 'mm/s' },
          { key: 'small_perimeter_speed', label: 'Small perimeters', type: 'text', placeholder: '50%' },
          { key: 'small_perimeter_threshold', label: 'Small perimeter threshold', type: 'number', step: '1', min: 0, max: 50, unit: 'mm' },
          { key: 'sparse_infill_speed', pkey: 'infill_speed', label: 'Sparse infill', type: 'number', step: '10', min: 5, max: 800, unit: 'mm/s' },
          { key: 'internal_solid_infill_speed', label: 'Internal solid infill', type: 'number', step: '10', min: 5, max: 800, unit: 'mm/s' },
          { key: 'top_surface_speed', label: 'Top surface', type: 'number', step: '10', min: 5, max: 600, unit: 'mm/s' },
          { key: 'support_speed', label: 'Support', type: 'number', step: '10', min: 5, max: 600, unit: 'mm/s' },
          { key: 'support_interface_speed', label: 'Support interface', type: 'number', step: '5', min: 5, max: 400, unit: 'mm/s' },
          { key: 'bridge_speed', label: 'Bridge', type: 'number', step: '5', min: 5, max: 300, unit: 'mm/s' },
          { key: 'internal_bridge_speed', label: 'Internal bridge', type: 'text', placeholder: '150%' },
          { key: 'travel_speed', pkey: 'travel_speed', label: 'Travel', type: 'number', step: '25', min: 20, max: 1200, unit: 'mm/s' },
        ],
      },
      {
        title: 'Overhang speed',
        fields: [
          { key: 'enable_overhang_speed', label: 'Slow down for overhangs', type: 'checkbox' },
          { key: 'overhang_1_4_speed', label: '10%–25% overhang', type: 'text', placeholder: '0 (full)' },
          { key: 'overhang_2_4_speed', label: '25%–50% overhang', type: 'number', step: '5', min: 0, max: 400, unit: 'mm/s' },
          { key: 'overhang_3_4_speed', label: '50%–75% overhang', type: 'number', step: '5', min: 0, max: 400, unit: 'mm/s' },
          { key: 'overhang_4_4_speed', label: '75%–100% overhang', type: 'number', step: '5', min: 0, max: 400, unit: 'mm/s' },
        ],
      },
      {
        title: 'Acceleration',
        fields: [
          { key: 'default_acceleration', label: 'Normal printing', type: 'number', step: '500', min: 100, max: 50000, unit: 'mm/s²' },
          { key: 'outer_wall_acceleration', label: 'Outer wall', type: 'number', step: '500', min: 100, max: 50000, unit: 'mm/s²' },
          { key: 'inner_wall_acceleration', label: 'Inner wall', type: 'number', step: '500', min: 100, max: 50000, unit: 'mm/s²' },
          { key: 'initial_layer_acceleration', label: 'Initial layer', type: 'number', step: '100', min: 100, max: 20000, unit: 'mm/s²' },
          { key: 'top_surface_acceleration', label: 'Top surface', type: 'number', step: '250', min: 100, max: 30000, unit: 'mm/s²' },
          { key: 'bridge_acceleration', label: 'Bridge', type: 'text', placeholder: '50%' },
          { key: 'sparse_infill_acceleration', label: 'Sparse infill', type: 'text', placeholder: '100%' },
          { key: 'travel_acceleration', label: 'Travel', type: 'number', step: '500', min: 100, max: 50000, unit: 'mm/s²' },
        ],
      },
    ],
  },
  {
    id: 'support',
    label: 'Support',
    sections: [
      {
        title: 'Support',
        fields: [
          { key: 'enable_support', pkey: 'supports', label: 'Supports', type: 'select', options: [['off', 'Off'], ['tree', 'Tree (auto)'], ['normal', 'Normal (auto)']] },
          { key: 'support_style', pkey: 'support_style', label: 'Style', type: 'select', options: [['default', 'Default'], ['tree_organic', 'Tree organic'], ['tree_slim', 'Tree slim'], ['tree_strong', 'Tree strong'], ['tree_hybrid', 'Tree hybrid'], ['snug', 'Snug'], ['grid', 'Grid']] },
          { key: 'support_threshold_angle', pkey: 'support_threshold', label: 'Threshold angle', type: 'number', step: '5', min: 1, max: 80, unit: '°' },
          { key: 'support_on_build_plate_only', pkey: 'support_on_build_plate_only', label: 'On build plate only', type: 'checkbox' },
          { key: 'support_critical_regions_only', label: 'Support critical regions only', type: 'checkbox' },
          { key: 'support_remove_small_overhang', label: 'Remove small overhangs', type: 'checkbox' },
          { key: 'support_base_pattern', label: 'Base pattern', type: 'select', options: [['', 'Default'], ['rectilinear', 'Rectilinear'], ['rectilinear-grid', 'Rectilinear grid'], ['honeycomb', 'Honeycomb'], ['lightning', 'Lightning'], ['hollow', 'Hollow']] },
          { key: 'support_base_pattern_spacing', label: 'Base pattern spacing', type: 'number', step: '0.25', min: 0.5, max: 20, unit: 'mm' },
          { key: 'support_angle', label: 'Pattern angle', type: 'number', step: '15', min: 0, max: 360, unit: '°' },
        ],
      },
      {
        title: 'Tree support',
        fields: [
          { key: 'tree_support_branch_angle', label: 'Tree branch angle', type: 'number', step: '5', min: 10, max: 80, unit: '°' },
          { key: 'tree_support_branch_diameter', label: 'Tree branch diameter', type: 'number', step: '0.5', min: 0.5, max: 20, unit: 'mm' },
          { key: 'tree_support_branch_diameter_angle', label: 'Branch diameter angle', type: 'number', step: '1', min: 0, max: 30, unit: '°' },
          { key: 'tree_support_wall_count', label: 'Tree wall loops', type: 'number', step: '1', min: 0, max: 5 },
          { key: 'tree_support_tip_diameter', label: 'Tree tip diameter', type: 'number', step: '0.1', min: 0.2, max: 5, unit: 'mm' },
          { key: 'tree_support_adaptive_layer_height', label: 'Adaptive layer height', type: 'checkbox' },
        ],
      },
      {
        title: 'Advanced support',
        fields: [
          { key: 'support_top_z_distance', pkey: 'support_top_z', label: 'Top Z distance', type: 'number', step: '0.02', min: 0, max: 1, unit: 'mm', auto: 'supportZ' },
          { key: 'support_bottom_z_distance', pkey: 'support_bottom_z', label: 'Bottom Z distance', type: 'number', step: '0.02', min: 0, max: 1, unit: 'mm', auto: 'supportZ' },
          { key: 'support_interface_top_layers', label: 'Top interface layers', type: 'number', step: '1', min: 0, max: 10, unit: 'layers' },
          { key: 'support_interface_bottom_layers', label: 'Bottom interface layers', type: 'number', step: '1', min: 0, max: 10, unit: 'layers' },
          { key: 'support_interface_pattern', label: 'Interface pattern', type: 'select', options: [['', 'Default'], ['auto', 'Auto'], ['rectilinear', 'Rectilinear'], ['concentric', 'Concentric'], ['rectilinear_interlaced', 'Rectilinear interlaced'], ['grid', 'Grid']] },
          { key: 'support_interface_spacing', label: 'Top interface spacing', type: 'number', step: '0.05', min: 0, max: 5, unit: 'mm' },
          { key: 'support_bottom_interface_spacing', label: 'Bottom interface spacing', type: 'number', step: '0.05', min: 0, max: 5, unit: 'mm' },
          { key: 'support_object_xy_distance', label: 'Support/object XY distance', type: 'number', step: '0.05', min: 0, max: 5, unit: 'mm' },
          { key: 'support_object_first_layer_gap', label: 'Support/object 1st layer gap', type: 'number', step: '0.05', min: 0, max: 5, unit: 'mm' },
          { key: 'support_expansion', label: 'Normal support expansion', type: 'number', step: '0.1', min: -2, max: 5, unit: 'mm' },
          { key: 'bridge_no_support', label: "Don't support bridges", type: 'checkbox' },
          { key: 'independent_support_layer_height', label: 'Independent support layer height', type: 'checkbox' },
        ],
      },
      {
        title: 'Raft',
        fields: [
          { key: 'raft_layers', label: 'Raft layers', type: 'number', step: '1', min: 0, max: 10, unit: 'layers' },
          { key: 'raft_contact_distance', label: 'Raft contact Z distance', type: 'number', step: '0.02', min: 0, max: 1, unit: 'mm' },
          { key: 'raft_expansion', label: 'Raft expansion', type: 'number', step: '0.5', min: 0, max: 20, unit: 'mm' },
          { key: 'raft_first_layer_density', label: 'First layer density', type: 'text', placeholder: '90%' },
          { key: 'raft_first_layer_expansion', label: 'First layer expansion', type: 'number', step: '0.5', min: 0, max: 20, unit: 'mm' },
        ],
      },
    ],
  },
  {
    id: 'multimaterial',
    label: 'Multimaterial',
    sections: [
      {
        title: 'Prime tower',
        fields: [
          { key: 'enable_prime_tower', label: 'Enable prime tower', type: 'checkbox' },
          { key: 'prime_tower_width', label: 'Prime tower width', type: 'number', step: '5', min: 10, max: 150, unit: 'mm' },
          { key: 'prime_volume', label: 'Prime volume', type: 'number', step: '5', min: 0, max: 200, unit: 'mm³' },
          { key: 'prime_tower_brim_width', label: 'Prime tower brim width', type: 'number', step: '1', min: 0, max: 20, unit: 'mm' },
          { key: 'wipe_tower_cone_angle', label: 'Prime tower cone angle', type: 'number', step: '5', min: 0, max: 45, unit: '°' },
          { key: 'flush_into_infill', label: 'Flush into object infill', type: 'checkbox' },
          { key: 'flush_into_support', label: 'Flush into object support', type: 'checkbox' },
        ],
      },
      {
        title: 'Filament for supports & roles',
        fields: [
          { key: 'support_filament', label: 'Support/raft base filament (0 = default)', type: 'number', step: '1', min: 0, max: 16 },
          { key: 'support_interface_filament', label: 'Support/raft interface filament (0 = default)', type: 'number', step: '1', min: 0, max: 16 },
          { key: 'wall_filament', label: 'Wall filament (0 = default)', type: 'number', step: '1', min: 0, max: 16 },
          { key: 'sparse_infill_filament', label: 'Infill filament (0 = default)', type: 'number', step: '1', min: 0, max: 16 },
        ],
      },
    ],
  },
  {
    id: 'others',
    label: 'Others',
    sections: [
      {
        title: 'Bed adhesion',
        fields: [
          { key: 'brim_type', pkey: 'brim', label: 'Brim type', type: 'select', options: [['auto_brim', 'Auto'], ['no_brim', 'No brim'], ['outer_only', 'Outer brim only'], ['outer_and_inner', 'Outer and inner brim']] },
          { key: 'brim_width', pkey: 'brim_width', label: 'Brim width', type: 'number', step: '0.5', min: 0, max: 30, unit: 'mm' },
          { key: 'brim_object_gap', label: 'Brim-object gap', type: 'number', step: '0.05', min: 0, max: 2, unit: 'mm' },
          { key: 'brim_ears_max_angle', label: 'Brim ears max angle', type: 'number', step: '5', min: 0, max: 180, unit: '°' },
          { key: 'skirt_loops', label: 'Skirt loops', type: 'number', step: '1', min: 0, max: 10 },
          { key: 'skirt_distance', label: 'Skirt distance', type: 'number', step: '0.5', min: 0, max: 30, unit: 'mm' },
          { key: 'skirt_height', label: 'Skirt height', type: 'number', step: '1', min: 1, max: 10, unit: 'layers' },
        ],
      },
      {
        title: 'Temperature & cooling',
        fields: [
          { key: 'nozzle_temperature', pkey: 'nozzle_temp', label: 'Nozzle temperature', type: 'number', step: '5', min: 150, max: 350, unit: '°C' },
          { key: 'nozzle_temperature_initial_layer', label: 'First layer nozzle temp', type: 'number', step: '5', min: 150, max: 350, unit: '°C' },
          { key: 'hot_plate_temp', pkey: 'bed_temp', label: 'Bed temperature', type: 'number', step: '5', min: 0, max: 130, unit: '°C' },
          { key: 'hot_plate_temp_initial_layer', label: 'First layer bed temp', type: 'number', step: '5', min: 0, max: 130, unit: '°C' },
          { key: 'fan_min_speed', label: 'Min fan speed', type: 'number', step: '5', min: 0, max: 100, unit: '%' },
          { key: 'fan_max_speed', label: 'Max fan speed', type: 'number', step: '5', min: 0, max: 100, unit: '%' },
          { key: 'overhang_fan_speed', label: 'Overhang fan speed', type: 'number', step: '5', min: 0, max: 100, unit: '%' },
          { key: 'close_fan_the_first_x_layers', label: 'No cooling for first layers', type: 'number', step: '1', min: 0, max: 10, unit: 'layers' },
          { key: 'full_fan_speed_layer', label: 'Full fan speed at layer', type: 'number', step: '1', min: 0, max: 20, unit: 'layers' },
        ],
      },
      {
        title: 'Retraction & Z-hop',
        fields: [
          { key: 'retraction_length', label: 'Retraction length', type: 'number', step: '0.1', min: 0, max: 15, unit: 'mm' },
          { key: 'retraction_speed', label: 'Retraction speed', type: 'number', step: '5', min: 5, max: 120, unit: 'mm/s' },
          { key: 'deretraction_speed', label: 'Deretraction speed', type: 'number', step: '5', min: 0, max: 120, unit: 'mm/s' },
          { key: 'z_hop', label: 'Z hop when retracting', type: 'number', step: '0.1', min: 0, max: 5, unit: 'mm' },
          { key: 'z_hop_types', label: 'Z hop type', type: 'select', options: [['', 'Default'], ['Auto Lift', 'Auto'], ['Normal Lift', 'Normal'], ['Slope Lift', 'Slope'], ['Spiral Lift', 'Spiral']] },
          { key: 'wipe', label: 'Wipe while retracting', type: 'checkbox' },
        ],
      },
      {
        title: 'Special mode',
        fields: [
          { key: 'print_sequence', label: 'Print sequence', type: 'select', options: [['', 'Default'], ['by layer', 'By layer'], ['by object', 'By object']] },
          { key: 'spiral_mode', label: 'Spiral vase', type: 'checkbox' },
          { key: 'fuzzy_skin', label: 'Fuzzy skin', type: 'select', options: [['', 'Default'], ['none', 'None'], ['contour', 'Contour'], ['allwalls', 'All walls'], ['all', 'Contour and hole']] },
          { key: 'fuzzy_skin_thickness', label: 'Fuzzy skin thickness', type: 'number', step: '0.05', min: 0.05, max: 2, unit: 'mm' },
          { key: 'fuzzy_skin_point_distance', label: 'Fuzzy skin point distance', type: 'number', step: '0.1', min: 0.1, max: 5, unit: 'mm' },
          { key: 'draft_shield', label: 'Draft shield', type: 'select', options: [['', 'Default'], ['disabled', 'Disabled'], ['limited', 'Limited'], ['enabled', 'Enabled']] },
          { key: 'ooze_prevention', label: 'Ooze prevention', type: 'checkbox' },
        ],
      },
    ],
  },
];

// Flat lookup helpers
export const ORCA_FIELDS = ORCA_TABS.flatMap((t) =>
  t.sections.flatMap((s) => s.fields.map((f) => ({ ...f, tab: t.id, section: s.title }))));

export const ORCA_BY_KEY = Object.fromEntries(ORCA_FIELDS.map((f) => [f.key, f]));
export const ORCA_STRUCTURED_PKEYS = new Set(ORCA_FIELDS.filter((f) => f.pkey).map((f) => f.pkey));
