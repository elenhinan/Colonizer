async function cfu_detect() {
   var id = parseInt($("#image")[0].src.split('/images/')[1])
   id = id?id:'';
   
   $.get(`/hive/${id}`, function(cfu_arr, status) {
      cfu_clear();
      for (let i=0;i<cfu_arr.length;i++) {
         cfu_add(cfu_arr[i]);
      }
      cfu_update_counts();
   });
}

$(document).ready(function() {
   $('#detect').on('click', cfu_detect)
   $('#detect').prop('disabled', false);
});
