'use strict';
'require view';

return view.extend({
	render: function() {
		var base = 'http://' + window.location.hostname + ':3000/';

		return E('div', {
			'style': 'width:100%;height:calc(100vh - 150px);min-height:520px;'
		}, [
			E('iframe', {
				'src': base,
				'title': 'SimAdmin SMS / VoLTE',
				'style': 'width:100%;height:100%;border:0;display:block;background:#fff',
				'allow': 'clipboard-read; clipboard-write; fullscreen'
			})
		]);
	},

	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
