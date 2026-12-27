import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { RangeSliderComponent } from "src/app/shared/components/range-slider/range-slider";
import { SharedModule } from "src/app/shared/shared.module";
import { FlatComponent } from "./flat/flat";
import { ControllerHeatingElementHistory } from "./history/heatingelement.module";
import { ModalComponent } from "./modal/modal";
import { ControllerIoHeatingElementHomeComponent } from "./new-navigation/new-navigation";

@NgModule({
    imports: [
        CommonModule,
        SharedModule,
        ControllerHeatingElementHistory,
        ControllerIoHeatingElementHomeComponent,
        RangeSliderComponent,
    ],
    declarations: [FlatComponent, ModalComponent],
    exports: [FlatComponent, ControllerIoHeatingElementHomeComponent],
})
export class ControllerIoHeatingElement {}
